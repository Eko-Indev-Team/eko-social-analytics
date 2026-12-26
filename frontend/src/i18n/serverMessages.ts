import { msg } from './I18nContext';

/**
 * I18N-SRV-1: server refusal messages the interface translates. Each entry is the server's exact English text (the
 * translation key); the API client passes every error message through the active language, so these appear
 * translated wherever a screen shows `error.message`. backend/tests/test_server_messages_i18n.py checks that every
 * entry is still a real server message and that the fixed refusals (read-only, demonstration workspace, provider write,
 * messaging off, rate limit, integration not configured, background sync off) are listed. Messages not listed here
 * (and messages with values filled in) are shown in English.
 */
export const SERVER_MESSAGES: readonly string[] = [
  msg('NADIA is in read-only integration mode: it reads from Meta but does not change anything there (ads, posts, comments, messages or webhook subscriptions). An administrator can lift this on the server.'),
  msg('The demonstration workspace shows sample data only: NADIA does not sync it with Meta or check its credentials.'),
  msg('This is the demonstration workspace: NADIA never sends changes to Meta from it (nothing is published, replied to, created, started, paused or changed there). Use a live workspace for real changes.'),
  msg('NADIA refused to send this change to Meta: it was not authorized for a live workspace.'),
  msg('Messaging is switched off on this server (MESSAGING_ENABLED=false): NADIA does not store or send messages. An administrator can enable it after Meta\'s App Review.'),
  msg('Too many attempts. Please wait and try again.'),
  msg('The Facebook Page integration is not configured on this server.'),
  msg('The Instagram integration is not configured on this server.'),
  msg('Background sync is not running on this server (REDIS_URL is not configured). See README → Background sync.'),
  msg('A lead form needs at least one question.'),
  msg('A multiple-choice question needs at least two answers.'),
  msg('A selected asset is reserved for another workspace.'),
  msg('Authorize at least one Page.'),
  msg('Choose a Pixel (Facebook settings) before publishing a website-conversion ad.'),
  msg('Connect a Facebook business and select its Page first.'),
  msg('Connect a Facebook business first.'),
  msg('Every lead-form question needs text.'),
  msg('Label the ad account as production or sandbox.'),
  msg('Meta did not grant this permission for the selected ad account.'),
  msg('Meta did not validate the credential for this app.'),
  msg('Meta no longer grants access to one of the selected assets.'),
  msg('NADIA cannot confirm the ADVERTISE task on the selected ad account, so it will not change ads.'),
  msg('Reauthorize the Facebook business connection.'),
  msg('Reconnect the selected Page.'),
  msg('Select a Facebook Page and ad account before choosing an Instagram identity.'),
  msg('Select a Facebook Page and ad account before using Ads.'),
  msg('Select an ad account before choosing a Pixel.'),
  msg('Select assets authorized by this Facebook business connection.'),
  msg('Select the default ad account first.'),
  msg('That Instagram account is not linked to the selected Facebook Page.'),
  msg('That Pixel is not available to the selected ad account.'),
  msg('The Facebook business connection is missing required permissions.'),
  msg('The Facebook business login did not grant the required Page discovery permissions.'),
  msg('The privacy policy link must be a website address like https://eko.in/privacy'),
  msg('The selected Page no longer links the chosen Instagram account. Choose the identity again.'),
  msg('The selected Pixel is no longer available to this ad account. Choose another one.'),
  msg('The selected ad account does not grant the required task.'),
  msg('This Facebook connection is Page-only. Authorize and select an ad account to use Ads.'),
  msg('This Facebook portfolio or asset is already connected.'),
  msg('This ad account is not selected for the workspace. An Admin selects it in Facebook settings.'),
  msg('This credential has expired. Reauthorize the business.'),
  msg('This is the workspace\'s default ad account. Choose another default before removing it.'),
  msg('Use a Facebook Login for Business System-user configuration.'),
];
