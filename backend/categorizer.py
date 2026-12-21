"""
backend/categorizer.py - Automatic Expense Categorization Engine for FinSync.

Implements:
1. Fast, transparent keyword-based classification (primary engine).
2. Optional scikit-learn Naive Bayes fallback trained on labeled synthetic/user
   examples when keyword rules do not match directly.
"""

from typing import Dict, List, Optional, Tuple

# Official FinSync categories (ordered for UI dropdowns)
CATEGORIES: List[str] = [
    "Food and Dining",
    "Shopping",
    "Transportation",
    "Education",
    "Entertainment",
    "Healthcare",
    "Groceries",
    "Utilities",
    "Travel",
    "Subscriptions",
    "Salary",
    "Other Income",
    "Transfers",
    "Others",
]

# Expense-only categories (used for spending budgets and expense charts)
EXPENSE_CATEGORIES: List[str] = [
    "Food and Dining",
    "Shopping",
    "Transportation",
    "Education",
    "Entertainment",
    "Healthcare",
    "Groceries",
    "Utilities",
    "Travel",
    "Subscriptions",
    "Others",
]

# Keyword mapping table (lowercase substrings -> FinSync category)
KEYWORD_RULES: Dict[str, List[str]] = {
    "Food and Dining": [
        "swiggy", "zomato", "dominos", "pizza", "burger", "kfc", "mcdonald",
        "starbucks", "cafe", "coffee", "restaurant", "biryani", "bakery",
        "canteen", "mess", "eatery", "dine", "food", "tea", "chai",
    ],
    "Groceries": [
        "blinkit", "zepto", "instamart", "bigbasket", "dmart", "jiomart",
        "reliance fresh", "supermarket", "grocery", "groceries", "kirana",
        "vegetables", "fruits", "dairy", "milk", "mother dairy", "amul",
    ],
    "Shopping": [
        "amazon", "flipkart", "myntra", "ajio", "meesho", "nykaa", "tatacliq",
        "croma", "decathlon", "zara", "h&m", "mall", "store", "mart", "shop",
        "retail", "electronics", "clothing", "footwear",
    ],
    "Transportation": [
        "uber", "ola", "rapido", "metro", "bus", "auto", "rickshaw", "cab",
        "taxi", "petrol", "diesel", "fuel", "hpcl", "bpcl", "indian oil",
        "parking", "toll", "fastag", "commute",
    ],
    "Travel": [
        "irctc", "makemytrip", "goibibo", "yatra", "cleartrip", "indigo",
        "air india", "vistara", "akasa", "flight", "train", "railway", "hotel",
        "oyo", "airbnb", "redbus", "resort", "booking",
    ],
    "Education": [
        "college", "university", "tuition", "fees", "exam", "udemy", "coursera",
        "edx", "unacademy", "byjus", "physicswallah", "books", "stationery",
        "library", "hostel", "semester", "course", "workshop",
    ],
    "Subscriptions": [
        "netflix", "spotify", "youtube premium", "prime video", "hotstar",
        "disney", "apple music", "icloud", "google one", "chatgpt", "openai",
        "notion", "canva", "subscription", "membership", "renewal",
    ],
    "Entertainment": [
        "bookmyshow", "pvr", "inox", "cinema", "movie", "theatre", "concert",
        "gaming", "steam", "playstation", "xbox", "bowling", "arcade", "event",
    ],
    "Healthcare": [
        "apollo", "pharmeasy", "1mg", "netmeds", "medplus", "pharmacy",
        "chemist", "hospital", "clinic", "doctor", "diagnostic", "pathology",
        "dental", "medical", "medicine", "health",
    ],
    "Utilities": [
        "electricity", "bescom", "mahavitaran", "mseb", "tata power", "adani",
        "water bill", "gas", "indane", "hp gas", "bharat gas", "broadband",
        "jiofiber", "airtel", "vi ", "bsnl", "recharge", "dth", "wifi", "rent",
        "maintenance", "bill",
    ],
    "Salary": [
        "salary", "payroll", "stipend", "wages", "monthly pay", "internship pay",
    ],
    "Other Income": [
        "scholarship", "cashback", "reward", "interest", "dividend", "refund",
        "reimbursement", "prize", "freelance", "allowance", "pocket money",
    ],
    "Transfers": [
        "self transfer", "own account", "internal transfer", "neft to self",
        "imps to self", "account transfer", "wallet load",
    ],
}

# Small built-in training corpus for optional scikit-learn fallback
_TRAINING_EXAMPLES: List[Tuple[str, str]] = [
    ("swiggy food order lunch", "Food and Dining"),
    ("zomato dinner biryani", "Food and Dining"),
    ("college cafe coffee snacks", "Food and Dining"),
    ("dmart monthly ration groceries", "Groceries"),
    ("blinkit milk bread vegetables", "Groceries"),
    ("amazon electronics headphones", "Shopping"),
    ("flipkart clothes order", "Shopping"),
    ("uber ride to campus", "Transportation"),
    ("indian oil petrol pump", "Transportation"),
    ("irctc train ticket pune", "Travel"),
    ("hotel booking trip", "Travel"),
    ("engineering semester college fees", "Education"),
    ("textbook stationery notebook", "Education"),
    ("netflix monthly plan", "Subscriptions"),
    ("spotify student plan", "Subscriptions"),
    ("pvr cinema movie tickets", "Entertainment"),
    ("apollo pharmacy medicine", "Healthcare"),
    ("jio mobile recharge", "Utilities"),
    ("electricity bill payment", "Utilities"),
    ("monthly internship stipend", "Salary"),
    ("merit scholarship credit", "Other Income"),
]


class ExpenseCategorizer:
    """Categorizes transactions using keyword rules with an optional ML fallback."""

    def __init__(self, use_ml_fallback: bool = True) -> None:
        self.use_ml_fallback = use_ml_fallback
        self._ml_pipeline = None
        if use_ml_fallback:
            self._init_ml_model()

    def _init_ml_model(self) -> None:
        """Lazily train a lightweight TF-IDF + MultinomialNB classifier."""
        try:
            from sklearn.feature_extraction.text import CountVectorizer
            from sklearn.naive_bayes import MultinomialNB
            from sklearn.pipeline import make_pipeline

            texts = [t for t, _ in _TRAINING_EXAMPLES]
            labels = [lbl for _, lbl in _TRAINING_EXAMPLES]
            pipeline = make_pipeline(CountVectorizer(), MultinomialNB())
            pipeline.fit(texts, labels)
            self._ml_pipeline = pipeline
        except Exception:
            # Gracefully degrade to keyword-only categorization if sklearn is unavailable
            self._ml_pipeline = None

    def categorize(
        self,
        merchant: str = "",
        description: str = "",
        transaction_type: str = "debit",
    ) -> Tuple[str, str]:
        """
        Return (category, method) where method is 'rule', 'ml', or 'default'.
        """
        txn_type = (transaction_type or "debit").lower()

        if txn_type == "transfer":
            return "Transfers", "rule"

        combined = f"{merchant or ''} {description or ''}".lower().strip()

        # 1. Keyword rule matching
        for category, keywords in KEYWORD_RULES.items():
            # Avoid classifying expenses as Salary/Other Income unless type is credit/refund
            if category in ("Salary", "Other Income") and txn_type == "debit":
                continue
            for kw in keywords:
                if kw in combined:
                    return category, "rule"

        # 2. Credit / Refund defaults if no keyword matched
        if txn_type in ("credit", "refund"):
            return "Other Income", "default"

        # 3. Optional ML prediction when confidence is reasonable
        if self.use_ml_fallback and self._ml_pipeline is not None and combined:
            try:
                probs = self._ml_pipeline.predict_proba([combined])[0]
                best_idx = int(probs.argmax())
                best_prob = float(probs[best_idx])
                predicted = str(self._ml_pipeline.classes_[best_idx])
                if best_prob >= 0.30 and predicted not in ("Salary", "Other Income"):
                    return predicted, "ml"
            except Exception:
                pass

        return "Others", "default"


# Shared singleton instance
categorizer = ExpenseCategorizer(use_ml_fallback=True)
