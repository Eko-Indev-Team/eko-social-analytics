import type { FacebookComment, FacebookDailyPoint, FacebookPage, FacebookPost, FacebookStatus } from '@/types/facebook';

/**
 * SAMPLE DATA — an "Eko India" Facebook Page for demo mode only. Nothing here comes from Facebook.
 *
 * 30 days of modest growth (about 4,800 → 5,200 followers), 8 posts in Hindi and English about SBI CSP / kiosk
 * recruitment (two of them scheduled), and comments on those posts, some still waiting for a Page reply.
 * Dates are relative to today so the 30-day window and the scheduled posts always look current.
 */

const DAY = 86_400_000;
const today = new Date();
today.setHours(10, 0, 0, 0);
const daysAgo = (n: number, hour = 10, minute = 0) => {
  const d = new Date(today.getTime() - n * DAY);
  d.setHours(hour, minute, 0, 0);
  return d.toISOString();
};
const daysAhead = (n: number, hour = 10) => daysAgo(-n, hour);
const isoDate = (n: number) => daysAgo(n).slice(0, 10);

export const DEMO_FACEBOOK_PAGE_ID = 'fbp_demo_eko';

export const demoFacebookPage: FacebookPage = {
  id: DEMO_FACEBOOK_PAGE_ID,
  pageId: '100000000000000',
  name: 'Eko India (sample)',
  pictureUrl: null,
  category: 'Financial service',
  followersCount: 5_214,
  fanCount: 4_986,
  status: 'connected',
  grantedScopes: ['pages_show_list', 'pages_read_engagement', 'pages_manage_posts', 'pages_manage_engagement', 'read_insights', 'pages_read_user_content'],
  missingScopes: [],
  connectedByName: 'Demo Owner',
  lastSyncedAt: daysAgo(0, 9, 30),
  lastError: null,
  link: null,
};

export const demoFacebookStatus: FacebookStatus = {
  configured: true,
  pages: [demoFacebookPage],
  canManage: true,
  canPublish: true,
  missingConfig: [],
};

/** Small deterministic wobble so the chart looks natural without random numbers. */
const wobble = (i: number, spread: number) => Math.round(Math.sin(i * 1.7) * spread + Math.cos(i * 0.9) * spread * 0.6);

/** 30 days, oldest first. Followers end at the Page's follower count. */
export const demoFacebookDaily: FacebookDailyPoint[] = Array.from({ length: 30 }, (_, idx) => {
  const ago = 29 - idx;
  const followers = demoFacebookPage.followersCount! - Math.round(ago * 14.2) + (ago > 0 ? Math.abs(wobble(idx, 4)) : 0);
  // Posting days (every 3–4 days) get a bump in reach.
  const postDay = idx % 4 === 1;
  const reach = 860 + idx * 9 + wobble(idx, 70) + (postDay ? 240 : 0);
  const engagements = Math.round(reach * (0.045 + (postDay ? 0.012 : 0))) + Math.abs(wobble(idx, 6));
  return { date: isoDate(ago), followers, reach, engagements };
});

export const demoFacebookPageViews = 1_684;

export const demoFacebookPosts: FacebookPost[] = [
  {
    id: 'fbpost_1',
    fbPostId: '100000000000000_9001',
    message: 'SBI CSP बनें और अपने गाँव में बैंकिंग सेवाएँ दें। Eko के साथ आज ही आवेदन करें। 👉 Apply link in comments.',
    permalink: null,
    createdTime: daysAgo(2, 11, 15),
    type: 'photo',
    mediaUrl: null,
    likes: 186,
    comments: 42,
    shares: 31,
    reach: 3_940,
    impressions: 5_210,
    engagedUsers: 268,
    status: 'published',
    scheduledPublishTime: null,
  },
  {
    id: 'fbpost_2',
    fbPostId: '100000000000000_9002',
    message: 'Become an SBI Customer Service Point (CSP) with Eko. Earn commission on every transaction. Investment ₹3–5 lakh. Call us or comment "CSP".',
    permalink: null,
    createdTime: daysAgo(5, 18, 0),
    type: 'link',
    mediaUrl: null,
    likes: 142,
    comments: 37,
    shares: 22,
    reach: 3_120,
    impressions: 4_050,
    engagedUsers: 214,
    status: 'published',
    scheduledPublishTime: null,
  },
  {
    id: 'fbpost_3',
    fbPostId: '100000000000000_9003',
    message: 'ESAF बैंक कियोस्क: बिना निवेश के शुरू करें, सिर्फ़ ₹1,999 रजिस्ट्रेशन। 10वीं पास भी आवेदन कर सकते हैं।',
    permalink: null,
    createdTime: daysAgo(9, 12, 30),
    type: 'photo',
    mediaUrl: null,
    likes: 211,
    comments: 58,
    shares: 47,
    reach: 4_480,
    impressions: 6_020,
    engagedUsers: 331,
    status: 'published',
    scheduledPublishTime: null,
  },
  {
    id: 'fbpost_4',
    fbPostId: '100000000000000_9004',
    message: 'Meet Sunita from Sitapur: she runs an Eko kiosk and serves 60+ customers a day. Your village can have one too.',
    permalink: null,
    createdTime: daysAgo(13, 17, 45),
    type: 'video',
    mediaUrl: null,
    likes: 264,
    comments: 29,
    shares: 39,
    reach: 4_870,
    impressions: 6_640,
    engagedUsers: 352,
    status: 'published',
    scheduledPublishTime: null,
  },
  {
    id: 'fbpost_5',
    fbPostId: '100000000000000_9005',
    message: 'CSP के लिए ज़रूरी दस्तावेज़: आधार, PAN, 12वीं की मार्कशीट, दुकान का फ़ोटो। सवाल हों तो कमेंट करें।',
    permalink: null,
    createdTime: daysAgo(18, 10, 0),
    type: 'status',
    mediaUrl: null,
    likes: 98,
    comments: 24,
    shares: 15,
    reach: 2_260,
    impressions: 2_910,
    engagedUsers: 141,
    status: 'published',
    scheduledPublishTime: null,
  },
  {
    id: 'fbpost_6',
    fbPostId: '100000000000000_9006',
    message: 'Kiosk recruitment drive in Bihar and UP this month. Graduates and 12th pass candidates welcome.',
    permalink: null,
    createdTime: daysAgo(24, 16, 20),
    type: 'photo',
    mediaUrl: null,
    likes: 123,
    comments: 18,
    shares: 12,
    reach: 2_640,
    impressions: 3_380,
    engagedUsers: 162,
    status: 'published',
    scheduledPublishTime: null,
  },
  {
    id: 'fbpost_7',
    fbPostId: null,
    message: 'Live Q&A this Saturday at 5 PM: how to open an SBI CSP with Eko. अपने सवाल अभी भेजें!',
    permalink: null,
    createdTime: null,
    type: 'status',
    mediaUrl: null,
    likes: null,
    comments: null,
    shares: null,
    reach: null,
    impressions: null,
    engagedUsers: null,
    status: 'scheduled',
    scheduledPublishTime: daysAhead(2, 17),
  },
  {
    id: 'fbpost_8',
    fbPostId: null,
    message: 'नया महीना, नए अवसर: Eko CSP partner बनें और हर लेन-देन पर कमीशन कमाएँ।',
    permalink: null,
    createdTime: null,
    type: 'photo',
    mediaUrl: null,
    likes: null,
    comments: null,
    shares: null,
    reach: null,
    impressions: null,
    engagedUsers: null,
    status: 'scheduled',
    scheduledPublishTime: daysAhead(5, 11),
  },
];

const short = (s: string | null) => (s && s.length > 60 ? `${s.slice(0, 57)}…` : s);
const on = (postId: string) => ({
  postId,
  postMessage: short(demoFacebookPosts.find((p) => p.id === postId)?.message ?? null),
});

export const demoFacebookComments: FacebookComment[] = [
  {
    id: 'fbc_1',
    fbCommentId: '9001_1',
    ...on('fbpost_1'),
    parentId: null,
    authorName: 'Ramesh Kumar',
    message: 'CSP के लिए कितना पैसा लगेगा? मैं गोरखपुर से हूँ।',
    createdTime: daysAgo(1, 20, 10),
    likeCount: 3,
    isHidden: false,
    repliedByPage: false,
    ourReplyId: null,
    ourReply: null,
  },
  {
    id: 'fbc_2',
    fbCommentId: '9001_2',
    ...on('fbpost_1'),
    parentId: null,
    authorName: 'Pooja Singh',
    message: 'Please share the apply link. Interested for my village in Bihar.',
    createdTime: daysAgo(1, 14, 5),
    likeCount: 1,
    isHidden: false,
    repliedByPage: false,
    ourReplyId: null,
    ourReply: null,
  },
  {
    id: 'fbc_3',
    fbCommentId: '9001_3',
    ...on('fbpost_1'),
    parentId: null,
    authorName: 'Anil Yadav',
    message: 'Already applied last week, no call yet. Kab tak call aayega?',
    createdTime: daysAgo(0, 9, 40),
    likeCount: 0,
    isHidden: false,
    repliedByPage: false,
    ourReplyId: null,
    ourReply: null,
  },
  {
    id: 'fbc_4',
    fbCommentId: '9002_1',
    ...on('fbpost_2'),
    parentId: null,
    authorName: 'Suresh Patel',
    message: 'CSP',
    createdTime: daysAgo(4, 19, 0),
    likeCount: 0,
    isHidden: false,
    repliedByPage: true,
    ourReplyId: 'r_4',
    ourReply: 'Thanks Suresh! Please share your PIN code and we will call you.',
  },
  {
    id: 'fbc_5',
    fbCommentId: '9002_2',
    ...on('fbpost_2'),
    parentId: null,
    authorName: 'Neha Verma',
    message: 'Is 12th pass enough or do I need graduation?',
    createdTime: daysAgo(3, 11, 25),
    likeCount: 2,
    isHidden: false,
    repliedByPage: false,
    ourReplyId: null,
    ourReply: null,
  },
  {
    id: 'fbc_6',
    fbCommentId: '9002_3',
    ...on('fbpost_2'),
    parentId: null,
    authorName: 'Promo Deals 24x7',
    message: 'Earn ₹50,000 per day from home!!! Click my profile',
    createdTime: daysAgo(3, 2, 15),
    likeCount: 0,
    isHidden: true,
    repliedByPage: false,
    ourReplyId: null,
    ourReply: null,
  },
  {
    id: 'fbc_7',
    fbCommentId: '9003_1',
    ...on('fbpost_3'),
    parentId: null,
    authorName: 'Mohd. Irfan',
    message: 'ESAF kiosk ke liye shop zaroori hai kya?',
    createdTime: daysAgo(8, 13, 0),
    likeCount: 4,
    isHidden: false,
    repliedByPage: true,
    ourReplyId: 'r_7',
    ourReply: 'हाँ इरफ़ान जी, एक छोटी दुकान या जगह चाहिए। अपना PIN कोड भेजें।',
  },
  {
    id: 'fbc_8',
    fbCommentId: '9003_2',
    ...on('fbpost_3'),
    parentId: null,
    authorName: 'Kavita Devi',
    message: 'मैं 10वीं पास हूँ, क्या मैं आवेदन कर सकती हूँ?',
    createdTime: daysAgo(7, 16, 45),
    likeCount: 5,
    isHidden: false,
    repliedByPage: false,
    ourReplyId: null,
    ourReply: null,
  },
  {
    id: 'fbc_9',
    fbCommentId: '9004_1',
    ...on('fbpost_4'),
    parentId: null,
    authorName: 'Rajesh Mishra',
    message: 'Great story! Sunita ji ko badhai.',
    createdTime: daysAgo(12, 18, 30),
    likeCount: 9,
    isHidden: false,
    repliedByPage: true,
    ourReplyId: 'r_9',
    ourReply: 'Thank you Rajesh ji! 🙏',
  },
  {
    id: 'fbc_10',
    fbCommentId: '9005_1',
    ...on('fbpost_5'),
    parentId: null,
    authorName: 'Deepak Sharma',
    message: 'PAN card nahi hai abhi, apply kar sakte hain?',
    createdTime: daysAgo(16, 10, 20),
    likeCount: 1,
    isHidden: false,
    repliedByPage: false,
    ourReplyId: null,
    ourReply: null,
  },
  {
    id: 'fbc_11',
    fbCommentId: '9006_1',
    ...on('fbpost_6'),
    parentId: null,
    authorName: 'Sanjay Gupta',
    message: 'Any opening in Muzaffarpur district?',
    createdTime: daysAgo(22, 15, 10),
    likeCount: 2,
    isHidden: false,
    repliedByPage: true,
    ourReplyId: 'r_11',
    ourReply: 'Yes Sanjay, there are openings. Please call our helpline.',
  },
];
