"""Videos and pictures of video / carousel ads: storage, checks, and the Meta upload cache.

Storage choice: NADIA has no object store or shared upload volume (the api / worker containers are read-only with a
tmpfs ``/tmp``), so the bytes go in Postgres, but never as one huge value: ``ads_studio_media`` holds one row per
video / thumbnail / card picture and ``ads_studio_media_chunks`` its bytes in ~8 MB parts. The browser uploads a video
in the same parts (one request each, below the 9 MB upload limit), and publish streams them to Meta part by part. Both
tables cascade with the draft and the workspace, so deleting either (privacy erasure included) leaves no orphan file.
Limits keep the database small: ``MAX_VIDEO_BYTES`` per video and ``MAX_DRAFT_MEDIA_BYTES`` per draft.

Meta upload cache: what NADIA uploaded to an ad account (image hash / video id) is kept on the draft under
``result.meta_media[<ad account>]["N:slot"] = {"ref": …, "sha256": …}``. "Preview on Meta" fills it and publish reuses
it while the file's checksum is unchanged, so the same file is never sent twice.
"""

from __future__ import annotations

import hashlib
import secrets
import struct
import time
from collections.abc import Callable, Iterator

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, undefer

from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.models import AdsStudioDraft, AdsStudioMedia, AdsStudioMediaChunk

from . import formats, images

CHUNK_BYTES = 8 * 1024 * 1024
MAX_VIDEO_BYTES = 100 * 1024 * 1024  # NADIA's own cap (Meta allows up to 4 GB: Ads Guide, Facebook Feed video)
MAX_DRAFT_MEDIA_BYTES = 300 * 1024 * 1024
MIN_VIDEO_BYTES = 1024
VIDEO_TYPES = ("video/mp4", "video/quicktime")
MIN_VIDEO_MS, MAX_VIDEO_MS = 1_000, 241 * 60 * 1_000  # Meta Ads Guide: 1 second to 241 minutes
VIDEO_READY_TIMEOUT = 90.0  # seconds publish / preview waits for Meta to finish processing a new video
VIDEO_POLL_SECONDS = 3.0


class MediaError(UnprocessableError):
    pass


# ------------------------------------------------------------------------------------------------ checks
def sniff_video(head: bytes) -> str | None:
    """ISO base media (MP4 / MOV): an ``ftyp`` box first. ``qt  `` brand → QuickTime, else MP4."""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video/quicktime" if head[8:12] == b"qt  " else "video/mp4"
    if len(head) >= 8 and head[4:8] in (b"moov", b"mdat", b"wide", b"free"):
        return "video/quicktime"
    return None


def parse_duration_ms(read: Callable[[int, int], bytes], size: int) -> int | None:
    """Length from the ``moov/mvhd`` box (timescale + duration), walking boxes without loading the file. None = unknown."""
    def boxes(start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
        offset = start
        while offset + 8 <= end:
            header = read(offset, 16)
            if len(header) < 8:
                return
            box_size, kind = struct.unpack(">I4s", header[:8])
            header_len = 8
            if box_size == 1 and len(header) >= 16:
                box_size, header_len = struct.unpack(">Q", header[8:16])[0], 16
            elif box_size == 0:
                box_size = end - offset
            if box_size < header_len:
                return
            yield kind, offset + header_len, offset + box_size
            offset += box_size

    for kind, body, end in boxes(0, size):
        if kind != b"moov":
            continue
        for inner, ibody, _iend in boxes(body, end):
            if inner != b"mvhd":
                continue
            head = read(ibody, 32)
            if not head:
                return None
            if head[0] == 1 and len(head) >= 32:
                timescale, duration = struct.unpack(">IQ", head[20:32])
            elif len(head) >= 20:
                timescale, duration = struct.unpack(">II", head[12:20])
            else:
                return None
            return int(duration * 1000 / timescale) if timescale else None
    return None


# ------------------------------------------------------------------------------------------------ rows
def list_for(db: Session, draft_id: str) -> list[AdsStudioMedia]:
    return list(db.scalars(select(AdsStudioMedia).where(AdsStudioMedia.draft_id == draft_id)
                           .order_by(AdsStudioMedia.position, AdsStudioMedia.slot)))


def ready_slots(db: Session, draft_id: str) -> set[tuple[int, str]]:
    return {(m.position, m.slot) for m in list_for(db, draft_id) if m.status == "ready"}


def get(db: Session, draft_id: str, media_id: str) -> AdsStudioMedia:
    row = db.get(AdsStudioMedia, media_id)
    if row is None or row.draft_id != draft_id:
        raise NotFoundError("That upload does not exist.")
    return row


def _remove(db: Session, row: AdsStudioMedia) -> None:
    db.execute(delete(AdsStudioMediaChunk).where(AdsStudioMediaChunk.media_id == row.id))
    db.delete(row)
    db.flush()


def _existing(db: Session, draft_id: str, position: int, slot: str) -> AdsStudioMedia | None:
    return db.scalar(select(AdsStudioMedia).where(AdsStudioMedia.draft_id == draft_id, AdsStudioMedia.position == position,
                                                  AdsStudioMedia.slot == slot))


def _check_slot(copy: dict, position: int, slot: str, kind: str) -> None:
    if not formats.SLOT.match(slot):
        raise MediaError("Unknown media slot.", details={"field": "slot"})
    if slot not in formats.slots_allowed(copy):
        raise MediaError(f"Ad {position} has no place for this file in its format ({formats.format_of(copy)}). Choose the format first.",
                         details={"field": "slot", "position": position})
    if formats.slot_kind(slot) != kind:
        raise MediaError("This place takes a " + formats.slot_kind(slot) + ", not a " + kind + ".", details={"field": "slot"})


def _draft_total(db: Session, draft_id: str, *, excluding: str | None = None) -> int:
    q = select(func.coalesce(func.sum(AdsStudioMedia.size_bytes), 0)).where(AdsStudioMedia.draft_id == draft_id)
    if excluding:
        q = q.where(AdsStudioMedia.id != excluding)
    return int(db.scalar(q) or 0)


def _check_total(db: Session, draft_id: str, adding: int, replacing: AdsStudioMedia | None) -> None:
    total = _draft_total(db, draft_id, excluding=replacing.id if replacing is not None else None) + adding
    if total > MAX_DRAFT_MEDIA_BYTES:
        raise MediaError(f"This draft's videos and pictures would exceed {MAX_DRAFT_MEDIA_BYTES // (1024 * 1024)} MB. Remove one first.")


def put_image(db: Session, draft: AdsStudioDraft, copy: dict, position: int, slot: str, data: bytes, declared: str | None) -> AdsStudioMedia:
    """A thumbnail or card picture (≤ 8 MB, JPEG / PNG / WebP, checked by its bytes). Replaces the slot's earlier file."""
    _check_slot(copy, position, slot, "image")
    try:
        content_type = images.validate(data, declared)
    except images.ImageError as exc:
        raise MediaError(exc.safe_message) from None
    old = _existing(db, draft.id, position, slot)
    _check_total(db, draft.id, len(data), old)
    if old is not None:
        _remove(db, old)
    row = AdsStudioMedia(id=f"med_{secrets.token_hex(8)}", draft_id=draft.id, position=position, slot=slot, kind="image",
                         content_type=content_type, size_bytes=len(data), received_bytes=len(data), status="ready",
                         sha256=hashlib.sha256(data).hexdigest())
    db.add(row)
    db.flush()
    db.add(AdsStudioMediaChunk(media_id=row.id, seq=0, data=data))
    db.flush()
    return row


def start_video(db: Session, draft: AdsStudioDraft, copy: dict, position: int, slot: str, *, size: int, content_type: str) -> AdsStudioMedia:
    """Begin a video upload: the browser then sends ``ceil(size / CHUNK_BYTES)`` parts and completes it."""
    _check_slot(copy, position, slot, "video")
    content_type = (content_type or "").split(";")[0].strip().lower()
    if content_type not in VIDEO_TYPES:
        raise MediaError("Upload an MP4 or MOV video.", details={"field": "contentType"})
    if size < MIN_VIDEO_BYTES:
        raise MediaError("The video file is empty or too small.", details={"field": "size"})
    if size > MAX_VIDEO_BYTES:
        raise MediaError(f"The video is too large (max {MAX_VIDEO_BYTES // (1024 * 1024)} MB in NADIA).", details={"field": "size"})
    old = _existing(db, draft.id, position, slot)
    _check_total(db, draft.id, size, old)
    if old is not None:
        _remove(db, old)
    row = AdsStudioMedia(id=f"med_{secrets.token_hex(8)}", draft_id=draft.id, position=position, slot=slot, kind="video",
                         content_type=content_type, size_bytes=size, received_bytes=0, status="uploading")
    db.add(row)
    db.flush()
    return row


def put_chunk(db: Session, row: AdsStudioMedia, seq: int, data: bytes) -> AdsStudioMedia:
    """One part, in order (a part may be sent again after a dropped connection; it replaces the earlier copy)."""
    if row.kind != "video" or row.status != "uploading":
        raise ConflictError("This upload is already finished.")
    parts = -(-row.size_bytes // CHUNK_BYTES)
    have = int(db.scalar(select(func.count()).select_from(AdsStudioMediaChunk).where(AdsStudioMediaChunk.media_id == row.id)) or 0)
    if seq < 0 or seq >= parts or seq > have:
        raise MediaError("Upload parts must be sent in order.", details={"field": "seq", "expected": have})
    expected = CHUNK_BYTES if seq < parts - 1 else row.size_bytes - CHUNK_BYTES * (parts - 1)
    if len(data) != expected:
        raise MediaError(f"Part {seq + 1} has the wrong size.", details={"field": "seq", "expectedBytes": expected})
    db.execute(delete(AdsStudioMediaChunk).where(AdsStudioMediaChunk.media_id == row.id, AdsStudioMediaChunk.seq == seq))
    db.add(AdsStudioMediaChunk(media_id=row.id, seq=seq, data=data))
    db.flush()
    row.received_bytes = int(db.scalar(select(func.coalesce(func.sum(func.length(AdsStudioMediaChunk.data)), 0))
                                       .where(AdsStudioMediaChunk.media_id == row.id)) or 0)
    db.flush()
    return row


def complete_video(db: Session, row: AdsStudioMedia) -> AdsStudioMedia:
    """Check the whole file (size, MP4/MOV signature, length 1 s – 241 min when readable) and mark it ready."""
    if row.status == "ready":
        return row
    if row.received_bytes != row.size_bytes:
        raise MediaError("Some parts of the video are missing. Upload it again.", details={"received": row.received_bytes})
    reader = ChunkReader(db, row)
    sniffed = sniff_video(reader.read(0, 16))
    if sniffed is None:
        _remove(db, row)
        raise MediaError("That file is not an MP4 or MOV video.")
    duration = parse_duration_ms(reader.read, row.size_bytes)
    if duration is not None and not MIN_VIDEO_MS <= duration <= MAX_VIDEO_MS:
        _remove(db, row)
        raise MediaError("Meta accepts videos from 1 second to 241 minutes long.")
    digest = hashlib.sha256()
    for part in reader.parts():
        digest.update(part)
    row.content_type, row.duration_ms, row.sha256, row.status = sniffed, duration, digest.hexdigest(), "ready"
    db.flush()
    return row


def remove(db: Session, draft_id: str, media_id: str) -> None:
    _remove(db, get(db, draft_id, media_id))


def prune(db: Session, draft: AdsStudioDraft, wanted: set[tuple[int, str]]) -> None:
    """Drop files whose ad / card / format no longer exists."""
    for row in list_for(db, draft.id):
        if (row.position, row.slot) not in wanted:
            _remove(db, row)


def copy_all(db: Session, source_id: str, target: AdsStudioDraft) -> None:
    """Duplicate a draft's media (a local copy; nothing on Meta)."""
    for row in list_for(db, source_id):
        if row.status != "ready":
            continue
        clone = AdsStudioMedia(id=f"med_{secrets.token_hex(8)}", draft_id=target.id, position=row.position, slot=row.slot, kind=row.kind,
                               content_type=row.content_type, size_bytes=row.size_bytes, received_bytes=row.received_bytes,
                               status="ready", sha256=row.sha256, duration_ms=row.duration_ms)
        db.add(clone)
        db.flush()
        for chunk in db.scalars(select(AdsStudioMediaChunk).options(undefer(AdsStudioMediaChunk.data))
                                .where(AdsStudioMediaChunk.media_id == row.id).order_by(AdsStudioMediaChunk.seq)):
            db.add(AdsStudioMediaChunk(media_id=clone.id, seq=chunk.seq, data=chunk.data))
        db.flush()


class ChunkReader:
    """Random / sequential reads over a media row's parts, loading one ~8 MB part at a time."""

    def __init__(self, db: Session, row: AdsStudioMedia) -> None:
        self.db, self.row = db, row
        self._seq: int | None = None
        self._data = b""

    def _part(self, seq: int) -> bytes:
        if self._seq != seq:
            self._data = self.db.scalar(select(AdsStudioMediaChunk.data).where(AdsStudioMediaChunk.media_id == self.row.id,
                                                                               AdsStudioMediaChunk.seq == seq)) or b""
            self._seq = seq
        return self._data

    def read(self, offset: int, length: int) -> bytes:
        out = bytearray()
        end = min(offset + length, self.row.size_bytes)
        while offset < end:
            seq, inner = divmod(offset, CHUNK_BYTES)
            part = self._part(seq)
            if inner >= len(part):
                break
            piece = part[inner:inner + (end - offset)]
            out.extend(piece)
            offset += len(piece)
        return bytes(out)

    def parts(self) -> Iterator[bytes]:
        parts = -(-self.row.size_bytes // CHUNK_BYTES)
        for seq in range(parts):
            yield self._part(seq)

    def all(self) -> bytes:
        return b"".join(self.parts())


# ------------------------------------------------------------------------------------------------ Meta upload (cache)
class Uploader:
    """Upload a draft's media to one ad account, reusing what is already there (same checksum). Writes go through the
    client (provider-write scope and the token rules apply). ``refs`` maps ``"N:slot"`` → Meta image hash / video id."""

    def __init__(self, db: Session, draft: AdsStudioDraft, account: str, *, sleep: Callable[[float], None] | None = None,
                 timeout: float | None = None) -> None:
        self.db, self.draft, self.account = db, draft, account.removeprefix("act_")
        self.sleep = sleep or time.sleep
        self.timeout = VIDEO_READY_TIMEOUT if timeout is None else timeout
        self.refs: dict[str, str] = {}
        self.uploaded: list[str] = []
        self.reused: list[str] = []

    def _cache(self) -> dict:
        return dict(((self.draft.result or {}).get("meta_media") or {}).get(self.account) or {})

    def _remember(self, key: str, ref: str, sha: str) -> None:
        result = dict(self.draft.result or {})
        everything = dict(result.get("meta_media") or {})
        mine = dict(everything.get(self.account) or {})
        mine[key] = {"ref": ref, "sha256": sha}
        everything[self.account] = mine
        result["meta_media"] = everything
        self.draft.result = result

    def _cached(self, key: str, sha: str) -> str | None:
        hit = self._cache().get(key)
        return hit["ref"] if isinstance(hit, dict) and hit.get("sha256") == sha and hit.get("ref") else None

    def known(self, key: str, data: bytes) -> str | None:
        """The ref already uploaded for these exact bytes (no upload)."""
        return self._cached(key, hashlib.sha256(data).hexdigest())

    def image(self, client, key: str, data: bytes, content_type: str) -> str:
        sha = hashlib.sha256(data).hexdigest()
        if (ref := self._cached(key, sha)) is not None:
            self.reused.append(key)
        else:
            ref = client.upload_image(data, content_type)
            self._remember(key, ref, sha)
            self.uploaded.append(key)
        self.refs[key] = ref
        return ref

    def media(self, client, row: AdsStudioMedia) -> str:
        key = f"{row.position}:{row.slot}"
        if row.status != "ready" or not row.sha256:
            raise UnprocessableError(f"Ad {row.position}: an upload is not finished yet.")
        cached = self._cached(key, row.sha256)
        if row.kind == "image":
            if cached is not None:
                self.reused.append(key)
                self.refs[key] = cached
                return cached
            return self.image(client, key, ChunkReader(self.db, row).all(), row.content_type)
        reader = ChunkReader(self.db, row)
        if cached is not None:
            video_id = cached
            self.reused.append(key)
        else:
            video_id = client.upload_video(size=row.size_bytes, read=reader.read, content_type=row.content_type, chunk_bytes=CHUNK_BYTES)
            self._remember(key, video_id, row.sha256)
            self.uploaded.append(key)
        client.wait_video_ready(video_id, timeout=self.timeout, sleep=self.sleep, poll=VIDEO_POLL_SECONDS)
        self.refs[key] = video_id
        return video_id

    def all_for(self, client, needed: list[tuple[int, str]], *, single_images: dict[int, tuple[bytes, str]]) -> dict[str, str]:
        """Upload every placeholder's file (``needed``) plus single pictures (``single_images``: position → bytes, type)."""
        rows = {(m.position, m.slot): m for m in list_for(self.db, self.draft.id)}
        for position, slot in needed:
            row = rows.get((position, slot))
            if row is None:
                raise UnprocessableError(f"Ad {position}: a {formats.slot_kind(slot)} is missing ({slot}).")
            self.media(client, row)
        for position, (data, content_type) in single_images.items():
            self.image(client, f"{position}:image", data, content_type)
        return self.refs
