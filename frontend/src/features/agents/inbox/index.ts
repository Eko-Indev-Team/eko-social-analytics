import type { ComponentType } from 'react';
import { ADS_FIELD_LABELS, CampaignDraftSummary, ChangeBudgetSummary, DraftVariantSummary, PauseAdSummary, type ActionSummaryProps } from './AdsActionSummary';
import { CONTENT_FIELD_LABELS, ReportSummary, ScheduledPostSummary } from './ContentActionSummary';
import { CommentSummary, ComplianceSummary, ENGAGEMENT_FIELD_LABELS } from './EngagementActionSummary';
import { AlertMetaSummary, ContentPlanSummary, PrivateReplySummary } from './GrowthActionSummary';
import { KnowledgeChangeSummary } from './KnowledgeActionSummary';
import { DmReplySummary, LaunchDraftSummary } from './Phase3ActionSummary';

export type { ActionSummaryProps } from './AdsActionSummary';

/** Kind-specific summaries shown at the top of an inbox card, by action kind. Add one line per kind. */
export const ACTION_SUMMARIES: Record<string, ComponentType<ActionSummaryProps>> = {
  change_budget: ChangeBudgetSummary,
  pause_ad: PauseAdSummary,
  resume_ad: PauseAdSummary,
  create_campaign_draft: CampaignDraftSummary,
  add_draft_variant: DraftVariantSummary,
  schedule_instagram_post: ScheduledPostSummary,
  schedule_facebook_post: ScheduledPostSummary,
  send_email_report: ReportSummary,
  update_tracker_sheet: ReportSummary,
  reply_instagram_comment: CommentSummary,
  reply_facebook_comment: CommentSummary,
  hide_comment: CommentSummary,
  convert_to_lead: CommentSummary,
  create_task: CommentSummary,
  flag_content: ComplianceSummary,
  block_action: ComplianceSummary,
  send_private_reply: PrivateReplySummary,
  share_content_plan: ContentPlanSummary,
  notify: AlertMetaSummary,
  propose_kb_change: KnowledgeChangeSummary,
  write_post_caption: ScheduledPostSummary,
  send_dm_reply: DmReplySummary,
  launch_campaign_draft: LaunchDraftSummary,
};

/** Labels of editable payload fields, by field name. */
export const ACTION_FIELD_LABELS: Record<string, string> = {
  ...ADS_FIELD_LABELS,
  ...CONTENT_FIELD_LABELS,
  ...ENGAGEMENT_FIELD_LABELS,
  summary: 'Summary',
  text: 'Reply text',
};
