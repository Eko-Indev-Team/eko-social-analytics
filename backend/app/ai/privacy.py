"""The one privacy gate every model call passes through (X-1).

Both entry points that reach a provider use it: ``AIGateway.generate`` (insights, comment classification, lead
summaries, ad copy) and ``AgentAI.ask`` (agent exceptions). A test asserts that no other module calls
``complete_structured``.

Two rules:

1. **Masking, always.** Phone numbers, e-mail addresses, Aadhaar-like numbers and other long digit runs are replaced
   before the text leaves NADIA. For customer data, @handles are masked too.
2. **Customer data needs approval.** Comments, messages and lead data are *customer data*. They go to a model only
   when ``AI_CUSTOMER_DATA_APPROVED=true``: Eko's explicit approval of the provider and processing policy. There is no
   exemption for an endpoint that *looks* local: an ``openai_compatible`` URL on localhost may be a proxy that forwards
   to an external provider, and NADIA cannot verify that it does not. *Business data* goes to the configured provider
   without that approval: aggregated metrics with no personal fields, and the workspace's own ad briefs.

Every ``AIGateway.generate`` call states its data class explicitly; a test lists the few call sites allowed to say
``business``.

Tests use synthetic data and set the approval explicitly. Demo rows never reach a model; the callers already refuse
them.
"""

from __future__ import annotations

import re
from typing import Literal

from app.core.config import Settings

from .errors import AIProcessingNotApprovedError
from .safety import mask_pii

DataClass = Literal["customer", "business"]

# @handle not preceded by a word character, "@" or "." (so e-mail addresses, already masked, never match twice).
_HANDLE = re.compile(r"(?<![\w@.])@[A-Za-z0-9_](?:[A-Za-z0-9_.]{0,28}[A-Za-z0-9_])?")


def customer_data_allowed(settings: Settings) -> bool:
    """Only Eko's explicit approval allows customer data to reach a model, whatever the provider or its URL."""
    return settings.ai_customer_data_approved is True


def mask_text(text: str, data_class: DataClass) -> str:
    masked = mask_pii(text)
    return _HANDLE.sub("[handle]", masked) if data_class == "customer" else masked


def prepare_user_text(settings: Settings, user: str, *, data_class: DataClass) -> str:
    """The masked text to send, or ``AIProcessingNotApprovedError`` when customer data may not leave NADIA."""
    if data_class == "customer" and not customer_data_allowed(settings):
        raise AIProcessingNotApprovedError()
    return mask_text(user, data_class)
