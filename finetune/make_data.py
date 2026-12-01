"""Generate a SYNTHETIC lead-triage dataset (labels are known by construction).
Some phrasings are held out of training and used only in the test set, to check the model generalises
beyond keywords. Usage: python make_data.py  -> data/train.jsonl, data/test.jsonl"""
import json
import random
from pathlib import Path

random.seed(7)
NEED = {  # (train phrasings, held-out test phrasings)
    "landing_page": (["a one-page landing page for our launch", "a single page to promote our event", "a simple homepage that collects signups",
                      "a launch page for our new product", "one scrolling page with pricing and a signup form"],
                     ["somewhere to send ad traffic that turns visitors into waitlist signups", "a page people land on from Instagram to register"]),
    "website": (["a new website for our business", "a redesign of our outdated site", "a 6-page company website", "a Webflow site with services and contact pages",
                 "a refresh of our WordPress website"],
                ["our online presence looks old and doesn't work on phones", "proper web pages for our services, team and contact details"]),
    "ecommerce": (["an online store for our products", "a Shopify shop with checkout", "an e-commerce site with a cart", "a store to sell our handmade products",
                   "product pages and a checkout"],
                  ["a way for customers to buy our candles on the internet and pay by card", "people to order and pay for our cakes from their phones"]),
    "mobile_app": (["an iOS and Android app design", "mobile app screens for our startup", "a UI for our fitness app", "app screens for booking appointments",
                    "a redesign of our mobile app"],
                   ["something customers can install on their phones to track orders", "an app that riders open on their smartphone"]),
    "ai_chatbot": (["an AI chatbot for our website", "a support bot that answers from our FAQ", "a GPT assistant trained on our documents",
                    "a RAG chatbot for our help centre", "an AI assistant to answer customer questions"],
                   ["something that replies to repetitive customer questions automatically using our manuals", "a virtual helper that knows our policies and chats with visitors"]),
    "automation": (["automation between our forms and CRM", "an n8n workflow to process leads", "a Zapier setup to connect our tools",
                    "AI agents that handle our order emails", "workflow automation for invoices"],
                   ["to stop copying data between spreadsheets by hand every evening", "new enquiries to move into our sales system without anyone retyping them"]),
    "other": (["a new logo and brand colours", "help translating our documents", "video editing for YouTube", "bookkeeping for our shop", "social media posting"],
              ["someone to write our monthly newsletter", "photography for our menu"]),
}
SIZE = {"small": (["It's a small, simple job.", "Just a quick project.", "Nothing complex."], ["Should be fairly minimal."]),
        "medium": (["About a normal-sized project.", "Around 5 sections or screens.", ""], ["Moderate scope, nothing unusual."]),
        "large": (["It's a big project with 20+ pages or screens.", "Complex, multi-language and lots of features.", "Enterprise scale with many integrations."],
                  ["There's quite a lot to it: dozens of templates and several user roles."])}
PRIORITY = {"high": (["We need it ASAP.", "Our deadline is next Friday.", "Budget is $5k and we want to start this week.", "It's urgent, we launch on the 10th."],
                     ["We'd love to have it live before our trade show in nine days."]),
            "medium": (["Hoping to start in the next month or so.", "Timeline is flexible but within the quarter.", ""], ["We're aiming for sometime after the holidays."]),
            "low": (["No rush at all, just exploring options.", "Just collecting quotes for next year.", "Only a rough idea for now."],
                    ["We're early, not committing to anything yet."])}
SPAM = ["We sell cheap SEO backlinks and guest posts, reply for prices.", "Earn 10% daily with our bitcoin trading bot, limited offer!",
        "Get a fast loan offer approved today, no credit check.", "Casino partnership: high commission guest posts available.",
        "Boost your site to #1 ranking with 5000 backlinks for $49."]
SPAM_TEST = ["Crypto signals group: join now for guaranteed forex profit.", "We offer viagra and pharmacy links for your blog."]
OPEN = ["Hi,", "Hello there!", "Hey Shravani,", "Good morning,", ""]
NAMES = ["Asha", "Leo", "Nina", "Omar", "Kiran", "Sara", "Tom", "Mira", "Raj", "Ana"]


def sample(held_out: bool) -> dict:
    pick = lambda pair: random.choice(pair[1] if held_out else pair[0])
    if random.random() < 0.1:
        text = random.choice(SPAM_TEST if held_out else SPAM)
        return {"text": text, "label": {"service": "other", "size": "small", "priority": "low", "spam": True}}
    service = random.choice(list(NEED))
    size = random.choice(list(SIZE))
    priority = "low" if service == "other" and random.random() < 0.7 else random.choice(list(PRIORITY))
    text = " ".join(x for x in [random.choice(OPEN), f"We're looking for {pick(NEED[service])}.", pick(SIZE[size]), pick(PRIORITY[priority]),
                                f"Thanks, {random.choice(NAMES)}"] if x)
    return {"text": text, "label": {"service": service, "size": size, "priority": priority, "spam": False}}


out = Path(__file__).parent / "data"
out.mkdir(exist_ok=True)
for name, n, held in [("train", 900, False), ("test", 160, True)]:
    with open(out / f"{name}.jsonl", "w", encoding="utf-8") as f:
        for _ in range(n):
            f.write(json.dumps(sample(held)) + "\n")
print("wrote", out)
