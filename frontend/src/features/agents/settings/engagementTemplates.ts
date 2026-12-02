/** engagement_responder FAQ reply templates (Team B). */

export type ResponderIntent = 'application' | 'eligibility' | 'product' | 'location' | 'positive_feedback' | 'complaint';
export type ResponderLang = 'en' | 'hinglish' | 'hi';
export type ResponderTemplates = Record<ResponderIntent, Record<ResponderLang, string>>;

/** Same defaults as the server (`app/agents/engagement_responder.py`); the server's copy wins once saved. */
export const ENGAGEMENT_DEFAULT_TEMPLATES: ResponderTemplates = {
  application: {
    en: 'Thank you {name}! To become an SBI CSP (Customer Service Point) with Eko, please fill the form at the link in our bio. Our team will get in touch with you.',
    hinglish: 'Thank you {name}! Eko ke saath SBI CSP (Customer Service Point) shuru karne ke liye bio mein diye link par form bharein. Hamari team aapse sampark karegi.',
    hi: 'धन्यवाद {name}! Eko के साथ SBI CSP (ग्राहक सेवा केंद्र) शुरू करने के लिए हमारे बायो में दिए लिंक पर फॉर्म भरें। हमारी टीम आपसे संपर्क करेगी।',
  },
  eligibility: {
    en: 'Hi {name}, eligibility depends on your PIN code, your education and the setup investment. Please fill the form at the link in our bio and our team will check it for you.',
    hinglish: 'Hi {name}, eligibility aapke PIN code, padhai aur setup investment par depend karti hai. Bio mein diye link par form bharein, hamari team check karke batayegi.',
    hi: 'नमस्ते {name}, योग्यता आपके पिन कोड, पढ़ाई और सेटअप निवेश पर निर्भर करती है। बायो में दिए लिंक पर फॉर्म भरें, हमारी टीम जाँच करके बताएगी।',
  },
  product: {
    en: 'Hi {name}, as an SBI CSP with Eko you earn a commission on each transaction you do for customers (deposits, withdrawals, transfers and more). Earnings depend on your work. Details are in the form at the link in our bio.',
    hinglish: 'Hi {name}, Eko ke saath SBI CSP ban kar aapko har transaction par commission milta hai (jama, nikasi, transfer aur bahut kuch). Kamai aapke kaam par depend karti hai. Details ke liye bio ka link dekhein.',
    hi: 'नमस्ते {name}, Eko के साथ SBI CSP बनकर आपको हर लेन-देन पर कमीशन मिलता है (जमा, निकासी, ट्रांसफर आदि)। कमाई आपके काम पर निर्भर करती है। पूरी जानकारी बायो के लिंक में है।',
  },
  location: {
    en: 'Thanks {name}! Availability depends on your PIN code. Please fill the form at the link in our bio with your PIN code and we will tell you if your area is open.',
    hinglish: 'Thanks {name}! Yeh aapke PIN code par depend karta hai. Bio ke link par form mein apna PIN code bharein, hum batayenge ki aapke area mein jagah hai ya nahi.',
    hi: 'धन्यवाद {name}! यह आपके पिन कोड पर निर्भर करता है। बायो के लिंक पर फॉर्म में अपना पिन कोड भरें, हम बताएंगे कि आपके क्षेत्र में जगह है या नहीं।',
  },
  positive_feedback: { en: 'Thank you {name}, glad you liked it! 🙏', hinglish: 'Bahut shukriya {name}! 🙏', hi: 'बहुत धन्यवाद {name}! 🙏' },
  complaint: {
    en: 'Sorry to hear this, {name}. Please send us a direct message with the details so our team can look into it.',
    hinglish: 'Sorry {name}, aapko pareshani hui. Kripya details ke saath humein DM karein, hamari team dekhegi.',
    hi: 'क्षमा करें {name}, आपको परेशानी हुई। कृपया पूरी जानकारी के साथ हमें मैसेज करें, हमारी टीम देखेगी।',
  },
};
