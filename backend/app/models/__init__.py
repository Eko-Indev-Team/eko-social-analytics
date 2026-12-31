"""SQLAlchemy models. Importing this package registers every table on ``Base.metadata``."""

from .ads import (
    AdsCreative, AdsCreativeImage, AdsCreativeLabel, AdsLead, AdsMetaAd, AdsOperation, AdsOptimization, AdsReferenceDataset,
    AdsDataSyncState, AdsEntity, AdsInsightDaily, AdsSpendingPolicy, AdsStudioAdImage, AdsStudioDraft, AdsStudioMedia, AdsStudioMediaChunk, AdsSyncRun, AdsTargetingRecord, AdsWebsiteSignup,
)
from .agents import Agent, AgentAction, AgentEvalCase, AgentEvalRun, AgentFeedback, AgentKnowledge, AgentRun, DirectMessage
from .ai import AIAnalysisCache, AIJob, AIResponseCache, AIUsageRecord, CommentClassification, LeadAISummary
from .auth import AuthSession, Invitation, PasswordResetToken, User
from .account import AccountDailyMetric, AccountKpi, AccountReportingPeriod, AccountTelemetry, AudienceBreakdown, AudienceSnapshot, InstagramAccount, SyncLog
from .base import Base
from .chat import ChatQuestion
from .campaign import Campaign, CampaignDetailExtras, CampaignLeadChannel, CampaignLeadFunnelStage, CampaignMetrics
from .content import ContentAnalytics, ContentItem
from .engagement import Comment, CommentPeriodSummary, CommentSentimentDaily, Lead
from .instagram import (
    InstagramAccountInsight, InstagramComment, InstagramConnection, InstagramDataDeletionRequest, InstagramMedia, InstagramMention,
    InstagramMediaInsight, InstagramOAuthState, InstagramSyncRun, InstagramToken, WorkerHeartbeat,
)
from .publishing import InstagramPublication, InstagramPublishAsset
from .post_calendar import FacebookVideoAsset, PostFirstComment, PostSeries, PostSeriesItem
from .privacy import DataRetentionPolicy, LegalHold
from .credentials import CredentialHealth, CredentialRevocation
from .facebook import FacebookComment, FacebookPage, FacebookPageDaily, FacebookPost, FacebookSyncJob
from .facebook_business import FacebookBusinessAsset, FacebookBusinessConnection
from .intelligence import ActivityActor, ActivityEvent, Insight, Notification, NotificationDelivery, NotificationPreference, RecommendedAction, Report, ReportCampaign, ReportContentItem, ReportRun
from .messaging import Conversation, Message, MessageAttachment, MessagingImportRun
from .webhooks import MetaWebhookEvent
from .workspace import ReferenceDocument, TeamMember, Workspace, WorkspaceDocument, WorkspaceSettings

__all__ = [
    "Agent", "AgentAction", "AgentEvalCase", "AgentEvalRun", "AgentFeedback", "AgentKnowledge", "AgentRun", "DirectMessage",
    "AdsCreative", "AdsCreativeImage", "AdsCreativeLabel", "AdsLead", "AdsMetaAd", "AdsOptimization", "AdsReferenceDataset",
    "AdsOperation", "AdsDataSyncState", "AdsEntity", "AdsInsightDaily", "AdsSpendingPolicy", "AdsStudioAdImage", "AdsStudioDraft", "AdsStudioMedia", "AdsStudioMediaChunk", "AdsSyncRun", "AdsTargetingRecord", "AdsWebsiteSignup",
    "AuthSession", "Invitation", "PasswordResetToken", "User", "WorkspaceDocument",
    "AIAnalysisCache", "AIJob", "AIResponseCache", "AIUsageRecord", "CommentClassification", "LeadAISummary",
    "InstagramAccountInsight", "InstagramComment", "InstagramConnection", "InstagramDataDeletionRequest", "InstagramMedia", "InstagramMention",
    "InstagramMediaInsight", "InstagramOAuthState", "InstagramSyncRun", "InstagramToken", "WorkerHeartbeat",
    "InstagramPublication", "InstagramPublishAsset", "FacebookVideoAsset", "PostFirstComment", "PostSeries", "PostSeriesItem", "DataRetentionPolicy", "LegalHold",
    "CredentialHealth", "CredentialRevocation", "FacebookBusinessAsset", "FacebookBusinessConnection", "FacebookComment", "FacebookPage", "FacebookPageDaily", "FacebookPost", "FacebookSyncJob", "MetaWebhookEvent",
    "Conversation", "Message", "MessageAttachment", "MessagingImportRun",
    "AccountDailyMetric", "AccountKpi", "AccountReportingPeriod", "AccountTelemetry", "ActivityActor", "ActivityEvent",
    "AudienceBreakdown", "AudienceSnapshot", "Base", "Campaign", "CampaignDetailExtras", "CampaignLeadChannel",
    "CampaignLeadFunnelStage", "CampaignMetrics", "Comment", "CommentPeriodSummary", "CommentSentimentDaily",
    "ContentAnalytics", "ContentItem", "Insight", "InstagramAccount", "Lead", "Notification", "NotificationDelivery", "NotificationPreference", "RecommendedAction",
    "ReferenceDocument", "Report", "ReportCampaign", "ReportContentItem", "ReportRun", "SyncLog", "TeamMember", "Workspace",
    "WorkspaceSettings", "ChatQuestion",
]
