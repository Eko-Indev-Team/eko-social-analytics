"""SQLAlchemy models. Importing this package registers every table on ``Base.metadata``."""

from .ads import (
    AdsCreative, AdsCreativeImage, AdsCreativeLabel, AdsLead, AdsMetaAd, AdsOptimization, AdsReferenceDataset, AdsStudioDraft,
    AdsSyncRun, AdsTargetingRecord, AdsWebsiteSignup,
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
    InstagramAccountInsight, InstagramComment, InstagramConnection, InstagramDataDeletionRequest, InstagramMedia,
    InstagramMediaInsight, InstagramOAuthState, InstagramSyncRun, InstagramToken, WorkerHeartbeat,
)
from .publishing import InstagramPublication, InstagramPublishAsset
from .facebook import FacebookComment, FacebookPage, FacebookPageDaily, FacebookPost
from .facebook_business import FacebookBusinessConnection
from .intelligence import ActivityActor, ActivityEvent, Insight, Notification, RecommendedAction, Report, ReportCampaign, ReportContentItem
from .webhooks import MetaWebhookEvent
from .workspace import ReferenceDocument, TeamMember, Workspace, WorkspaceDocument, WorkspaceSettings

__all__ = [
    "Agent", "AgentAction", "AgentEvalCase", "AgentEvalRun", "AgentFeedback", "AgentKnowledge", "AgentRun", "DirectMessage",
    "AdsCreative", "AdsCreativeImage", "AdsCreativeLabel", "AdsLead", "AdsMetaAd", "AdsOptimization", "AdsReferenceDataset",
    "AdsStudioDraft", "AdsSyncRun", "AdsTargetingRecord", "AdsWebsiteSignup",
    "AuthSession", "Invitation", "PasswordResetToken", "User", "WorkspaceDocument",
    "AIAnalysisCache", "AIJob", "AIResponseCache", "AIUsageRecord", "CommentClassification", "LeadAISummary",
    "InstagramAccountInsight", "InstagramComment", "InstagramConnection", "InstagramDataDeletionRequest", "InstagramMedia",
    "InstagramMediaInsight", "InstagramOAuthState", "InstagramSyncRun", "InstagramToken", "WorkerHeartbeat",
    "InstagramPublication", "InstagramPublishAsset",
    "FacebookBusinessConnection", "FacebookComment", "FacebookPage", "FacebookPageDaily", "FacebookPost", "MetaWebhookEvent",
    "AccountDailyMetric", "AccountKpi", "AccountReportingPeriod", "AccountTelemetry", "ActivityActor", "ActivityEvent",
    "AudienceBreakdown", "AudienceSnapshot", "Base", "Campaign", "CampaignDetailExtras", "CampaignLeadChannel",
    "CampaignLeadFunnelStage", "CampaignMetrics", "Comment", "CommentPeriodSummary", "CommentSentimentDaily",
    "ContentAnalytics", "ContentItem", "Insight", "InstagramAccount", "Lead", "Notification", "RecommendedAction",
    "ReferenceDocument", "Report", "ReportCampaign", "ReportContentItem", "SyncLog", "TeamMember", "Workspace",
    "WorkspaceSettings", "ChatQuestion",
]
