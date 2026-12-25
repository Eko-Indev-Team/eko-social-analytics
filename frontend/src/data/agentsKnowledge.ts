import type { AgentAction, AgentRunDetail, KnowledgeEntry, KnowledgeKind, KnowledgeRef } from '@/types/agents';

/**
 * DEMO DATA — every agent's own knowledge base (phase 2, docs/AGENTS_PLAN.md §2b (d)). The seed rows are the server's
 * real day-one seeds (`knowledge_seed` of each agent in backend/app/agents), so the sample shows exactly what a new
 * workspace starts with. On top: one entry a person edited, one an agent changed through an approved proposal, and
 * one proposal still waiting. Api mode never reads this file.
 */
const now = Date.now();
const ago = (minutes: number) => new Date(now - minutes * 60_000).toISOString();
const ahead = (minutes: number) => new Date(now + minutes * 60_000).toISOString();
const SEEDED_AT = ago(9 * 24 * 60);

type SeedRow = [id: string, agentKey: string, kind: KnowledgeKind, key: string, body: Record<string, unknown>];

// Generated from the backend seeds (same keys, kinds and bodies).
const SEEDS: SeedRow[] = [
  ["akb_demo_001", "lead_followup", "template", "template.ask_missing", {"en": "Hi {name}, thank you for your interest in becoming an SBI Kiosk (CSP) partner with Eko. To check if you are eligible, please share {missing}.", "hi": "नमस्ते {name}, Eko के साथ SBI कियोस्क (CSP) पार्टनर बनने में रुचि दिखाने के लिए धन्यवाद। आपकी पात्रता जाँचने के लिए कृपया {missing} बताएं।"}],
  ["akb_demo_002", "lead_followup", "template", "template.esaf_pitch", {"en": "Hi {name}, the SBI kiosk model may not fit right now, but ESAF Small Finance Bank's zero-investment banking correspondent model could. Would you like to know more?", "hi": "नमस्ते {name}, अभी SBI कियोस्क मॉडल आपके लिए सही नहीं बैठ रहा, लेकिन ESAF स्मॉल फाइनेंस बैंक का बिना निवेश वाला बैंकिंग कॉरेस्पॉन्डेंट मॉडल आपके लिए सही हो सकता है। क्या आप इसके बारे में और जानना चाहेंगे?"}],
  ["akb_demo_003", "lead_followup", "template", "template.reminder_prefix", {"en": "Reminder: ", "hi": "याद दिला रहे हैं: "}],
  ["akb_demo_004", "lead_followup", "template", "template.fields", {"en": {"pincode": "your area PIN code", "education": "your highest education", "investment": "whether you can invest the minimum amount"}, "hi": {"pincode": "अपने इलाके का पिन कोड", "education": "अपनी सबसे ऊँची पढ़ाई", "investment": "क्या आप न्यूनतम राशि निवेश कर सकते हैं"}}],
  ["akb_demo_005", "lead_followup", "template", "template.and", {"en": " and ", "hi": " और "}],
  ["akb_demo_006", "lead_followup", "template", "template.name_fallback", {"en": "there", "hi": "जी"}],
  ["akb_demo_007", "engagement_responder", "template", "template.application", {"en": "Thank you {name}! To become an SBI CSP (Customer Service Point) with Eko, please fill the form at the link in our bio. Our team will get in touch with you.", "hinglish": "Thank you {name}! Eko ke saath SBI CSP (Customer Service Point) shuru karne ke liye bio mein diye link par form bharein. Hamari team aapse sampark karegi.", "hi": "धन्यवाद {name}! Eko के साथ SBI CSP (ग्राहक सेवा केंद्र) शुरू करने के लिए हमारे बायो में दिए लिंक पर फॉर्म भरें। हमारी टीम आपसे संपर्क करेगी।"}],
  ["akb_demo_008", "engagement_responder", "template", "template.eligibility", {"en": "Hi {name}, eligibility depends on your PIN code, your education and the setup investment. Please fill the form at the link in our bio and our team will check it for you.", "hinglish": "Hi {name}, eligibility aapke PIN code, padhai aur setup investment par depend karti hai. Bio mein diye link par form bharein, hamari team check karke batayegi.", "hi": "नमस्ते {name}, योग्यता आपके पिन कोड, पढ़ाई और सेटअप निवेश पर निर्भर करती है। बायो में दिए लिंक पर फॉर्म भरें, हमारी टीम जाँच करके बताएगी।"}],
  ["akb_demo_009", "engagement_responder", "template", "template.product", {"en": "Hi {name}, as an SBI CSP with Eko you earn a commission on each transaction you do for customers (deposits, withdrawals, transfers and more). Earnings depend on your work. Details are in the form at the link in our bio.", "hinglish": "Hi {name}, Eko ke saath SBI CSP ban kar aapko har transaction par commission milta hai (jama, nikasi, transfer aur bahut kuch). Kamai aapke kaam par depend karti hai. Details ke liye bio ka link dekhein.", "hi": "नमस्ते {name}, Eko के साथ SBI CSP बनकर आपको हर लेन-देन पर कमीशन मिलता है (जमा, निकासी, ट्रांसफर आदि)। कमाई आपके काम पर निर्भर करती है। पूरी जानकारी बायो के लिंक में है।"}],
  ["akb_demo_010", "engagement_responder", "template", "template.location", {"en": "Thanks {name}! Availability depends on your PIN code. Please fill the form at the link in our bio with your PIN code and we will tell you if your area is open.", "hinglish": "Thanks {name}! Yeh aapke PIN code par depend karta hai. Bio ke link par form mein apna PIN code bharein, hum batayenge ki aapke area mein jagah hai ya nahi.", "hi": "धन्यवाद {name}! यह आपके पिन कोड पर निर्भर करता है। बायो के लिंक पर फॉर्म में अपना पिन कोड भरें, हम बताएंगे कि आपके क्षेत्र में जगह है या नहीं।"}],
  ["akb_demo_011", "engagement_responder", "template", "template.positive_feedback", {"en": "Thank you {name}, glad you liked it! 🙏", "hinglish": "Bahut shukriya {name}! 🙏", "hi": "बहुत धन्यवाद {name}! 🙏"}],
  ["akb_demo_012", "engagement_responder", "template", "template.complaint", {"en": "Sorry to hear this, {name}. Please send us a direct message with the details so our team can look into it.", "hinglish": "Sorry {name}, aapko pareshani hui. Kripya details ke saath humein DM karein, hamari team dekhegi.", "hi": "क्षमा करें {name}, आपको परेशानी हुई। कृपया पूरी जानकारी के साथ हमें मैसेज करें, हमारी टीम देखेगी।"}],
  ["akb_demo_013", "ads_watchdog", "playbook", "playbook.fatigue", {"text": "Open the Creative studio agent to get new copy variants for this campaign."}],
  ["akb_demo_014", "ads_watchdog", "playbook", "playbook.spend_spike", {"text": "Check budgets and any ad that was changed recently."}],
  ["akb_demo_015", "ads_watchdog", "playbook", "playbook.zero_leads", {"text": "Check the lead form, the budget and the audience."}],
  ["akb_demo_016", "campaign_planner", "template", "template.campaign_name", {"text": "{districts} · leads · from {start}"}],
  ["akb_demo_017", "creative_studio", "template", "template.earn-hi", {"id": "earn-hi", "angle": "earnings", "language": "hindi", "headline": "SBI Kiosk Operator बनने का अवसर", "primaryText": "अपने इलाके में बैंकिंग सेवाओं से जुड़ें और स्थिर मासिक आय का अवसर पाएं।", "description": "स्थिर मासिक आय का अवसर", "ctaText": "आज ही आवेदन करें"}],
  ["akb_demo_018", "creative_studio", "template", "template.earn-en", {"id": "earn-en", "angle": "earnings", "language": "english", "headline": "Earn a steady local income", "primaryText": "Become an SBI Kiosk Operator and build a steady monthly income serving people in your own area.", "description": "Steady monthly income", "ctaText": "आज ही आवेदन करें"}],
  ["akb_demo_019", "creative_studio", "template", "template.sbi-hi", {"id": "sbi-hi", "angle": "trust_sbi", "language": "hindi", "headline": "SBI के साथ सीधा जुड़ाव", "primaryText": "अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं। SBI Kiosk Operator बनने का अवसर जानें।", "description": "SBI Kiosk Operator बनने का अवसर जानें", "ctaText": "अभी आवेदन करें"}],
  ["akb_demo_020", "creative_studio", "template", "template.sbi-en", {"id": "sbi-en", "angle": "trust_sbi", "language": "english", "headline": "Work with the trusted SBI name", "primaryText": "Run an SBI Customer Service Point in your area and bring trusted banking to your neighbours.", "description": "Training and support included", "ctaText": "अभी जानकारी प्राप्त करें"}],
  ["akb_demo_021", "creative_studio", "template", "template.esaf-hi", {"id": "esaf-hi", "angle": "zero_investment_esaf", "language": "hindi", "headline": "बिना निवेश के बैंकिंग सेवा", "primaryText": "12वीं पास हैं? ESAF बैंक के साथ बिना निवेश के अपने इलाके में बैंकिंग सेवाएं दें।", "description": "प्रशिक्षण एवं सहयोग उपलब्ध", "ctaText": "अभी जानकारी प्राप्त करें"}],
  ["akb_demo_022", "creative_studio", "template", "template.esaf-en", {"id": "esaf-en", "angle": "zero_investment_esaf", "language": "english", "headline": "Start with no investment", "primaryText": "12th pass? Offer ESAF Bank banking services in your area with no investment.", "description": "Training and support included", "ctaText": "अभी जानकारी प्राप्त करें"}],
  ["akb_demo_023", "creative_studio", "template", "template.women-hi", {"id": "women-hi", "angle": "community_women", "language": "hindi", "headline": "अपने इलाके में नई पहचान बनाएं", "primaryText": "महिलाओं के लिए सम्मानजनक काम: अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं।", "description": "अपने क्षेत्र में सम्मानजनक कार्य", "ctaText": "आज ही शुरुआत करें"}],
  ["akb_demo_024", "creative_studio", "template", "template.women-en", {"id": "women-en", "angle": "community_women", "language": "english", "headline": "A respected role in your community", "primaryText": "Women and community leaders: bring banking services to your neighbours as an SBI Kiosk Operator.", "description": "Respected work close to home", "ctaText": "आज ही शुरुआत करें"}],
  ["akb_demo_025", "creative_studio", "template", "template.local-hi", {"id": "local-hi", "angle": "local_language", "language": "hindi", "headline": "{district} में बैंकिंग सेवा केंद्र", "primaryText": "{district} में अपने इलाके के लोगों तक बैंकिंग सेवाएं पहुंचाएं। SBI Kiosk Operator बनने का अवसर जानें।", "description": "अपने इलाके में बैंकिंग सेवाएं", "ctaText": "आज ही आवेदन करें"}],
  ["akb_demo_026", "creative_studio", "template", "template.local-en", {"id": "local-en", "angle": "local_language", "language": "english", "headline": "Banking for {district}", "primaryText": "Bring SBI banking services to {district}: become a Kiosk Operator in your own area.", "description": "Your area, your kiosk", "ctaText": "अभी आवेदन करें"}],
  ["akb_demo_027", "compliance_guard", "rule", "rule.claim_guaranteed_income", {"id": "claim_guaranteed_income", "category": "banned_claim", "label": "Guaranteed income claim", "severity": "block", "type": "phrases", "phrases": ["guaranteed income", "guaranteed earning", "guaranteed earnings", "guaranteed salary", "guaranteed profit", "fixed income", "fixed monthly income", "assured income", "pakki kamai", "pakki income", "guaranteed kamai", "fix kamai", "गारंटीड इनकम", "गारंटीड कमाई", "पक्की कमाई", "निश्चित आय", "गारंटी आय"], "message": "Do not promise a guaranteed or fixed income. Say that CSPs earn a commission on each transaction.", "enabled": true, "channels": null, "builtIn": true}],
  ["akb_demo_028", "compliance_guard", "rule", "rule.claim_100_guaranteed", {"id": "claim_100_guaranteed", "category": "banned_claim", "label": "\"100% guaranteed\" claim", "severity": "block", "type": "regex", "patterns": ["100\\s*(%|percent|pratishat|प्रतिशत)\\s*(guarantee[d]?|pakka|sure|गारंटी|पक्का)", "\\bguarantee[d]?\\s*100\\s*%"], "message": "Do not write \"100% guaranteed\" (or \"100% pakka\").", "enabled": true, "phrases": [], "channels": null, "builtIn": true}],
  ["akb_demo_029", "compliance_guard", "rule", "rule.claim_no_risk", {"id": "claim_no_risk", "category": "banned_claim", "label": "\"No risk\" claim", "severity": "block", "type": "phrases", "phrases": ["no risk", "zero risk", "risk free", "risk-free", "without any risk", "koi risk nahi", "bina risk", "bilkul safe", "कोई रिस्क नहीं", "बिना जोखिम", "कोई जोखिम नहीं", "जोखिम मुक्त"], "message": "Every business has some risk. Do not say \"no risk\" or \"risk free\".", "enabled": true, "channels": null, "builtIn": true}],
  ["akb_demo_030", "compliance_guard", "rule", "rule.claim_government_job", {"id": "claim_government_job", "category": "banned_claim", "label": "Government or bank job claim", "severity": "block", "type": "phrases", "phrases": ["government job", "govt job", "govt. job", "sarkari naukri", "sarkari job", "bank job", "bank ki naukri", "permanent job", "सरकारी नौकरी", "बैंक की नौकरी", "बैंक में नौकरी", "पक्की नौकरी"], "message": "A CSP is a business partnership with Eko, not a government or bank job.", "enabled": true, "channels": null, "builtIn": true}],
  ["akb_demo_031", "compliance_guard", "rule", "rule.fake_urgency", {"id": "fake_urgency", "category": "banned_claim", "label": "Fake urgency", "severity": "warn", "type": "phrases", "phrases": ["last chance", "only today", "today only", "limited seats", "offer ends today", "hurry up", "apply immediately", "only few seats", "sirf aaj", "aaj hi apply", "aakhri mauka", "jaldi karein", "jaldi karo", "आखिरी मौका", "सिर्फ आज", "केवल आज", "जल्दी करें", "सीमित सीटें"], "message": "Avoid pressure words like \"last chance\" or \"only today\" unless there is a real deadline.", "enabled": true, "channels": null, "builtIn": true}],
  ["akb_demo_032", "compliance_guard", "rule", "rule.brand_sbi_impersonation", {"id": "brand_sbi_impersonation", "category": "brand", "label": "Implies being SBI", "severity": "block", "type": "regex", "patterns": ["\\bwe\\s+are\\s+(the\\s+)?(sbi|state\\s+bank)\\b", "\\b(sbi|state\\s+bank\\s+of\\s+india)\\s+official\\b", "\\bofficial\\s+(sbi|state\\s+bank)\\b", "\\bthis\\s+is\\s+(sbi|state\\s+bank)\\b", "\\b(sbi|state\\s+bank)\\s+(team|branch)\\s+(here|se)\\b", "\\bhum\\s+(sbi|state\\s+bank)\\s+(se\\s+)?(hai|hain)\\b", "हम\\s*(एसबीआई|SBI|स्टेट\\s*बैंक)\\s*(से)?\\s*(है|हैं)", "\\bsbi\\s+ki\\s+(taraf|or)\\s+se\\b"], "message": "Do not imply that NADIA or Eko is SBI. Say \"SBI CSP (Customer Service Point) through Eko\".", "enabled": true, "phrases": [], "channels": null, "builtIn": true}],
  ["akb_demo_033", "compliance_guard", "rule", "rule.brand_sbi_csp_wording", {"id": "brand_sbi_csp_wording", "category": "brand", "label": "SBI without \"CSP\"", "severity": "warn", "type": "builtin", "check": "sbi_without_csp", "channels": ["post", "ad"], "message": "When you name SBI, say \"SBI CSP\" or \"SBI Customer Service Point\" so it is clear this is a CSP, not the bank.", "enabled": true, "phrases": [], "builtIn": true}],
  ["akb_demo_034", "compliance_guard", "rule", "rule.brand_esaf_name", {"id": "brand_esaf_name", "category": "brand", "label": "ESAF name", "severity": "warn", "type": "regex", "patterns": ["\\besaf\\s+bank\\b"], "message": "The bank's name is \"ESAF Small Finance Bank\" (not \"ESAF Bank\").", "enabled": true, "phrases": [], "channels": null, "builtIn": true}],
  ["akb_demo_035", "compliance_guard", "rule", "rule.meta_personal_attributes", {"id": "meta_personal_attributes", "category": "meta_policy", "label": "Personal attributes (Meta policy)", "severity": "block", "type": "regex", "patterns": ["\\bare\\s+you\\s+(poor|unemployed|jobless|in\\s+debt|broke|struggling|bankrupt|sick|disabled|divorced|depressed)\\b", "\\b(you\\s+are|you're)\\s+(poor|unemployed|jobless|in\\s+debt|broke)\\b", "\\bkya\\s+aap\\s+(berozgar|garib|gareeb|bekar|kangal|karz\\s+mein)\\b", "\\baap\\s+(berozgar|garib|gareeb)\\s+(ho|hain|hai)\\b", "क्या\\s+आप\\s+(बेरोजगार|गरीब|कर्ज\\s*में|बेकार)"], "message": "Meta does not allow text that asserts or implies a personal attribute (finances, job, health). Talk about the opportunity instead.", "enabled": true, "phrases": [], "channels": null, "builtIn": true}],
  ["akb_demo_036", "compliance_guard", "rule", "rule.meta_sensitive_words", {"id": "meta_sensitive_words", "category": "meta_policy", "label": "Policy-sensitive words", "severity": "warn", "type": "phrases", "phrases": ["get rich", "rich quick", "double your money", "paisa double", "loan guaranteed", "instant loan", "earn lakhs", "lakhs per month", "पैसा डबल", "लाखों कमाएं"], "message": "Meta reviews \"get rich\" style money claims strictly; rephrase as commission per transaction.", "enabled": true, "channels": null, "builtIn": true}],
  ["akb_demo_037", "compliance_guard", "rule", "rule.pii_phone", {"id": "pii_phone", "category": "pii", "label": "Phone number in public text", "severity": "block", "type": "builtin", "check": "phone", "channels": ["public_reply", "post", "ad"], "message": "Do not post a phone number publicly. Ask the person to send a direct message or fill the form.", "enabled": true, "phrases": [], "builtIn": true}],
  ["akb_demo_038", "compliance_guard", "rule", "rule.pii_aadhaar", {"id": "pii_aadhaar", "category": "pii", "label": "Aadhaar-like number", "severity": "block", "type": "builtin", "check": "aadhaar", "channels": ["public_reply", "post", "ad", "message", "email"], "message": "A 12-digit Aadhaar-like number must never be posted or sent.", "enabled": true, "phrases": [], "builtIn": true}],
  ["akb_demo_039", "compliance_guard", "rule", "rule.pii_email", {"id": "pii_email", "category": "pii", "label": "Email address in a public reply", "severity": "warn", "type": "builtin", "check": "email", "channels": ["public_reply"], "message": "Avoid personal email addresses in public replies.", "enabled": true, "phrases": [], "builtIn": true}],
  ["akb_demo_040", "compliance_guard", "rule", "rule.style_all_caps", {"id": "style_all_caps", "category": "style", "label": "ALL CAPS", "severity": "warn", "type": "builtin", "check": "all_caps", "message": "Too much text in capital letters reads as shouting (and Meta may reject the ad).", "enabled": true, "phrases": [], "channels": null, "builtIn": true}],
  ["akb_demo_041", "compliance_guard", "rule", "rule.style_punctuation", {"id": "style_punctuation", "category": "style", "label": "Excessive punctuation", "severity": "warn", "type": "builtin", "check": "punctuation", "message": "Use at most one ! or ? at a time.", "enabled": true, "phrases": [], "channels": null, "builtIn": true}],
  ["akb_demo_042", "compliance_guard", "rule", "rule.language_mismatch", {"id": "language_mismatch", "category": "language", "label": "Language does not match the audience", "severity": "warn", "type": "builtin", "check": "language_mismatch", "message": "The text is in a different language from its audience (for example an English reply to a Hindi comment).", "enabled": true, "phrases": [], "channels": null, "builtIn": true}],
  ["akb_demo_043", "creative_studio", "template", "repost.template", {"text": "{caption}\n\n▶ Watch it on our Instagram: {permalink}"}],
  ["akb_demo_044", "creative_studio", "template", "caption.csp_invite_en", {"language": "en", "text": "Open an SBI Customer Service Point (CSP) in your village with Eko and serve your neighbours with banking every day. Apply today: link in bio. #EkoIndia #SBICSP #DigitalIndia"}],
  ["akb_demo_045", "creative_studio", "template", "caption.csp_invite_hi", {"language": "hi", "text": "Eko के साथ अपने गाँव में SBI ग्राहक सेवा केंद्र (CSP) खोलिए और हर दिन लोगों को बैंकिंग सेवा दीजिए। आज ही आवेदन करें: लिंक bio में। #EkoIndia #SBICSP #DigitalIndia"}],
  ["akb_demo_046", "creative_studio", "template", "caption.csp_story_en", {"language": "en", "text": "Meet the Eko CSPs who bring cash withdrawals, deposits and account opening to their village. {day_name} is a good day to start. Link in bio. #EkoIndia #SBICSP"}],
  ["akb_demo_047", "reporter", "template", "template.subject", {"text": "NADIA {report} report: {period}"}],
  ["akb_demo_048", "reporter", "template", "template.body", {"text": "Hello team,\n\nHere is the NADIA {report} report for {period}.\n\n{sections}\n\n{friday_win}\n\nAll numbers come from NADIA's own data. Meta ads last synced: {meta_synced}.\nSent by the NADIA Reporter agent."}],
  ["akb_demo_049", "reporter", "template", "template.friday_win", {"text": "Friday win: {leads} leads this week ({leads_delta} vs last week), {qualified} qualified. Best ad: {top_ad}."}],
  ["akb_demo_050", "reporter", "template", "template.friday_win_hi", {"text": "शुक्रवार की जीत: इस हफ़्ते {leads} लीड ({leads_delta} पिछले हफ़्ते के मुकाबले), {qualified} योग्य। सबसे अच्छा विज्ञापन: {top_ad}।"}],
  ["akb_demo_051", "funnel_roi", "rule", "rule.column_aliases", {"phone": ["phone", "mobile", "phone_number", "mobile_number", "msisdn"], "lead_id": ["lead_id", "leadid", "lead", "nadia_lead_id"], "application_date": ["application_date", "applied_on", "application", "applied_date"], "onboarded_date": ["onboarded_date", "onboarded_on", "onboarding_date", "onboarded"], "csp_id": ["csp_id", "csp_code", "csp"], "district": ["district"]}],
  ["akb_demo_052", "ops_watchdog", "playbook", "fix_link.agents", {"href": "/agents", "label": "Open Agents"}],
  ["akb_demo_053", "ops_watchdog", "playbook", "fix_link.instagram", {"href": "/settings?tab=instagram", "label": "Reconnect Instagram"}],
  ["akb_demo_054", "ops_watchdog", "playbook", "fix_link.facebook", {"href": "/facebook", "label": "Open Facebook Page settings"}],
  ["akb_demo_055", "ops_watchdog", "playbook", "fix_link.ads", {"href": "/ads", "label": "Open Ads"}],
  ["akb_demo_056", "ops_watchdog", "playbook", "fix_link.background", {"href": "/settings?tab=data-sync", "label": "Check background sync"}],
  ["akb_demo_057", "lead_catcher", "template", "template.private_reply", {"en": "Hi {name}, thanks for your interest in opening an Eko SBI Customer Service Point! You can apply here: {applyUrl}. Reply with your PIN code and we will tell you if a CSP is open in your area.", "hi": "नमस्ते {name}, Eko SBI ग्राहक सेवा केंद्र (CSP) में रुचि के लिए धन्यवाद! आवेदन यहाँ करें: {applyUrl}। अपना PIN कोड भेजिए, हम बताएँगे कि आपके इलाके में CSP खुल सकता है या नहीं।", "hinglish": "Namaste {name}, Eko SBI CSP mein interest ke liye dhanyavaad! Apply yahan karein: {applyUrl}. Apna PIN code bhejiye, hum batayenge ki aapke area mein CSP khul sakta hai ya nahi."}],
  ["akb_demo_058", "content_calendar", "playbook", "pillar.opportunity", {"theme": "Business opportunity", "idea": "Why open an SBI CSP with Eko: daily footfall, serving the village, a respected role."}],
  ["akb_demo_059", "content_calendar", "playbook", "pillar.proof", {"theme": "CSP story", "idea": "A real Eko CSP: who they are, what they do each day, what changed for them."}],
  ["akb_demo_060", "content_calendar", "playbook", "pillar.howto", {"theme": "How to apply", "idea": "Three steps to apply, the documents needed and the apply link."}],
  ["akb_demo_061", "content_calendar", "playbook", "pillar.service", {"theme": "Services explained", "idea": "One banking service a CSP offers (cash withdrawal, deposit, account opening) in 15 seconds."}],
  ["akb_demo_062", "content_calendar", "playbook", "pillar.faq", {"theme": "Answering comments", "idea": "Answer the most asked question from this week's comments."}],
  ["akb_demo_063", "content_calendar", "playbook", "pillar.trust", {"theme": "Trust & safety", "idea": "Eko is an authorised SBI business correspondent: how to spot fake offers."}],
  ["akb_demo_064", "follow_through", "template", "template.digest_line", {"text": "• {count} approval(s) in the inbox expire within {within} h (the first in about {first} h)."}],
  ["akb_demo_065", "follow_through", "playbook", "playbook.why_digest", {"text": "Proposals in the inbox will expire unseen unless someone decides them; one digest instead of many alerts."}],
  // Phase 3 (2026-12-25): the four new agents' own knowledge; captions moved from content_scheduler to creative_studio above.
  ["akb_demo_066", "content_scheduler", "rule", "rule.caption_use", {"maxAgeDays": 30, "text": "Use only captions a person approved in the Creative studio; otherwise the slot waits."}],
  ["akb_demo_067", "goal_keeper", "rule", "goal.revenue", {"amount": 10000000, "basis": "spend", "start": "2026-10-01", "end": "2026-12-31", "valuePerCsp": null}],
  ["akb_demo_068", "goal_keeper", "threshold", "rule.targets", {"minLeadsForRates": 10}],
  ["akb_demo_069", "link_keeper", "rule", "rule.apply_hosts", {"hosts": ["kiosk.eko.in"]}],
  ["akb_demo_070", "link_keeper", "rule", "rule.utm", {"required": ["utm_source", "utm_medium", "utm_campaign"]}],
  ["akb_demo_071", "link_keeper", "threshold", "threshold.http_check", {"timeoutSeconds": 5, "maxChecksPerRun": 20}],
  ["akb_demo_072", "ad_launcher", "rule", "rule.launch_checklist", {"maxDailyBudget": 2000, "maxTotalBudget": 60000, "requireTargeting": true, "requireCompliance": true, "requireTrackedLink": true, "requireImage": true, "trackedParams": ["utm_source", "utm_campaign"], "lookbackDays": 30}],
  ["akb_demo_073", "dm_responder", "template", "faq.application", {"keywords": ["apply", "form", "kaise"], "en": "Thanks for writing to Eko! You can apply to open an SBI CSP here: {link}", "hinglish": "Eko ko message karne ke liye dhanyavaad! SBI CSP ke liye yahan apply karein: {link}"}],
  ["akb_demo_074", "dm_responder", "template", "template.dm_fallback", {"en": "Thanks for your message! Our team will reply soon. Meanwhile you can apply here: {link}", "hinglish": "Message ke liye dhanyavaad! Hamari team jaldi reply karegi. Tab tak yahan apply karein: {link}"}],
  ["akb_demo_075", "dm_responder", "rule", "rule.dm_window", {"hours": 24, "link": "https://kiosk.eko.in/signup?utm_source=instagram&utm_medium=dm&utm_campaign=dm_responder"}],
];

const entry = (row: SeedRow, extra: Partial<KnowledgeEntry> = {}): KnowledgeEntry => ({
  id: row[0],
  agentKey: row[1],
  kind: row[2],
  key: row[3],
  body: row[4],
  version: 1,
  status: 'active',
  source: 'seed',
  note: null,
  actionId: null,
  createdBy: null,
  createdByName: null,
  approvedBy: null,
  approvedByName: null,
  approvedAt: SEEDED_AT,
  createdAt: SEEDED_AT,
  updatedAt: SEEDED_AT,
  ...extra,
});

const seedRow = (agentKey: string, key: string) => SEEDS.find((r) => r[1] === agentKey && r[3] === key)!;

const appTemplate = seedRow('engagement_responder', 'template.application');
const proofPillar = seedRow('content_calendar', 'pillar.proof');

export const demoKnowledge: KnowledgeEntry[] = [
  ...SEEDS.map((row) =>
    row === appTemplate || row === proofPillar ? entry(row, { status: 'retired', updatedAt: ago(row === appTemplate ? 2 * 24 * 60 : 3 * 24 * 60) }) : entry(row),
  ),
  // A person edited the application reply (a new version; the seed is kept as history).
  entry([`${appTemplate[0]}_v2`, appTemplate[1], appTemplate[2], appTemplate[3], {
    ...appTemplate[4],
    en: 'Thank you {name}! You can apply to open an SBI CSP with Eko at the link in our bio. Our team will call you to explain the next steps.',
  }], {
    version: 2, source: 'manual', note: 'Mention the call-back so people know what happens next.', createdBy: 'usr-mansi', createdByName: 'Mansi Kanchan',
    approvedBy: 'usr-mansi', approvedByName: 'Mansi Kanchan', approvedAt: ago(2 * 24 * 60), createdAt: ago(2 * 24 * 60), updatedAt: ago(2 * 24 * 60),
  }),
  // The content calendar proposed a sharper idea for its CSP story pillar; a person approved it.
  entry([`${proofPillar[0]}_v2`, proofPillar[1], proofPillar[2], proofPillar[3], {
    ...proofPillar[4],
    idea: 'A real Eko CSP in 30 seconds: the shop, a customer served, and what the extra income changed at home.',
  }], {
    version: 2, source: 'learned', note: 'CSP story reels with a customer on screen kept 2x the average watch time over the last 6 weeks.',
    actionId: 'aga_demo_kb_done', approvedBy: 'usr-mansi', approvedByName: 'Mansi Kanchan', approvedAt: ago(3 * 24 * 60), createdAt: ago(3 * 24 * 60),
    updatedAt: ago(3 * 24 * 60),
  }),
];

const fatigue = seedRow('ads_watchdog', 'playbook.fatigue');

/** A proposal still waiting for a person: the Ads watchdog wants to sharpen its own fatigue advice. */
export const demoKnowledgeProposals: AgentAction[] = [
  {
    id: 'aga_demo_kb_pending',
    runId: 'agr_demo_kb',
    agentKey: 'ads_watchdog',
    agentTitle: 'Ads watchdog',
    kind: 'propose_kb_change',
    target: { type: 'agent_knowledge', id: fatigue[3] },
    payload: {
      owner: 'ads_watchdog',
      op: 'change',
      key: fatigue[3],
      kind: fatigue[2],
      reason: 'Three of the last four tired ads recovered fastest after a new hook in the first 3 seconds, not a new caption.',
      before: fatigue[4],
      after: { text: 'Open the Creative studio agent and ask for a new opening hook (first 3 seconds); a new caption alone rarely helps.' },
      body: { text: 'Open the Creative studio agent and ask for a new opening hook (first 3 seconds); a new caption alone rarely helps.' },
      baseVersion: 1,
    },
    finalPayload: null,
    rationale: 'Three of the last four tired ads recovered fastest after a new hook in the first 3 seconds, not a new caption.',
    evidence: [
      { label: 'Tired ads that recovered', value: '3 of 4 (new hook)', source: 'ads_meta_ads + agent_actions' },
      { label: 'Knowledge used', value: 'playbook.fatigue v1', source: 'agent_knowledge · ads_watchdog', kb: [{ id: fatigue[0], key: fatigue[3], version: 1 }] },
    ],
    confidence: 0.6,
    risk: 'medium',
    status: 'proposed',
    requiresApproval: true,
    autonomyLevel: 2,
    suggestionOnly: false,
    fingerprint: `kb:ads_watchdog:${fatigue[3]}:change:1`,
    decidedBy: null,
    decidedAt: null,
    result: null,
    canUndo: false,
    editableFields: [],
    permission: 'settings:manage',
    createdAt: ago(50),
    executedAt: null,
    expiresAt: ahead(72 * 60 - 50),
  },
];

/** The Ops watchdog's fix links it read on its sample runs ("Knowledge used" on the run and its alerts). */
export const OPS_WATCHDOG_KB_USED: KnowledgeRef[] = ['fix_link.instagram', 'fix_link.ads']
  .map((key) => seedRow('ops_watchdog', key))
  .map((row) => ({ id: row[0], key: row[3], version: 1 }));

/** Adds the "Knowledge used" trace to the sample run and the alerts it raised. */
export function attachDemoKnowledgeUse(runs: AgentRunDetail[], actions: AgentAction[], runId = 'agr_demo_01'): void {
  const kb = OPS_WATCHDOG_KB_USED;
  const run = runs.find((r) => r.id === runId);
  if (run) run.contextSnapshot = { ...run.contextSnapshot, kb };
  for (const action of actions.filter((a) => a.runId === runId)) {
    action.evidence = [...action.evidence, { label: 'Knowledge used', value: kb.map((k) => `${k.key} v${k.version}`).join(', '), source: 'agent_knowledge · ops_watchdog', kb }];
  }
}
