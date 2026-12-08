"""Which companies count as "big" for the Jobs filter: a built-in list C can edit on the Profile page."""
import re

from . import db

# Well-known large employers that hire interns and new grads. Matched on whole words after the
# legal suffix is dropped, so "Google LLC" and "Amazon Web Services" match "Google" and "Amazon".
DEFAULT = [
    # Big tech and software
    "Google", "Alphabet", "Meta", "Facebook", "Apple", "Amazon", "Microsoft", "Netflix", "NVIDIA", "IBM",
    "Oracle", "Salesforce", "Adobe", "Intel", "AMD", "Advanced Micro Devices", "Qualcomm", "Cisco",
    "Broadcom", "Texas Instruments", "Micron", "Applied Materials", "Lam Research", "KLA", "Analog Devices",
    "Dell", "HP", "Hewlett Packard Enterprise", "VMware", "SAP", "ServiceNow", "Workday", "Intuit",
    "Autodesk", "Uber", "Lyft", "Airbnb", "DoorDash", "Instacart", "Snap", "Pinterest", "Reddit",
    "LinkedIn", "Twitter", "PayPal", "Block", "Square", "Stripe", "Shopify", "Spotify", "Atlassian",
    "Palantir", "Snowflake", "Databricks", "OpenAI", "Anthropic", "TikTok", "ByteDance", "Samsung", "Sony",
    "Siemens", "Tesla", "SpaceX", "Zoom", "Dropbox", "Electronic Arts", "Activision Blizzard", "Roblox",
    "eBay", "Expedia", "Booking", "Yahoo", "Epic Systems", "Cognizant", "Accenture", "Capgemini",
    "Infosys", "Tata Consultancy Services", "Wipro", "Western Digital", "Seagate", "Arm", "Marvell",
    "Synopsys", "Cadence", "Akamai", "Cloudflare", "Datadog", "Twilio", "Okta", "Palo Alto Networks",
    "CrowdStrike", "Fortinet", "Bloomberg", "Thomson Reuters", "Garmin", "Motorola Solutions",
    # Startups, AI labs and fast-growing tech (whole first words that don't name unrelated companies)
    "Figma", "Ramp", "Notion", "Vercel", "Plaid", "Brex", "Rippling", "Scale AI", "Retool", "Airtable",
    "Canva", "Discord", "Duolingo", "Robinhood", "Coinbase", "Affirm", "Chime", "Asana", "HubSpot",
    "MongoDB", "Confluent", "GitLab", "Samsara", "Verkada", "Anduril", "Waymo", "Zoox", "Nuro",
    "Perplexity", "Cohere", "Hugging Face", "xAI", "Anysphere", "Cursor", "Replit", "Supabase",
    "Benchling", "Faire", "Gusto", "Grammarly", "Etsy", "Wayfair", "Mistral AI", "Glean",
    # Trading firms
    "Hudson River Trading", "Jump Trading", "IMC", "IMC Trading", "Optiver", "Susquehanna",
    "Tower Research Capital", "DRW", "Five Rings", "Citadel Securities",
    # Finance
    "JPMorgan", "JPMorgan Chase", "J.P. Morgan", "Goldman Sachs", "Morgan Stanley", "Bank of America",
    "Citi", "Citigroup", "Citibank", "Wells Fargo", "Capital One", "American Express", "Visa", "Mastercard",
    "BlackRock", "Charles Schwab", "Fidelity", "Fidelity Investments", "Vanguard", "State Street",
    "BNY", "BNY Mellon", "Barclays", "HSBC", "Deutsche Bank", "UBS", "Credit Suisse", "Nomura", "RBC",
    "TD", "Citadel", "Two Sigma", "Jane Street", "Bridgewater", "D. E. Shaw", "Point72", "Millennium",
    "Prudential", "MetLife", "Allstate", "Progressive", "State Farm", "Travelers", "Liberty Mutual",
    "Nationwide", "USAA", "Northwestern Mutual", "AIG", "Discover", "Synchrony", "PNC", "U.S. Bank",
    "Truist", "Ally", "S&P Global", "Moody's", "Nasdaq", "Intercontinental Exchange",
    # Consulting and accounting
    "Deloitte", "PwC", "PricewaterhouseCoopers", "EY", "Ernst & Young", "KPMG", "McKinsey",
    "Boston Consulting Group", "BCG", "Bain", "Booz Allen Hamilton", "Gartner",
    # Aerospace, defense, industrial
    "Lockheed Martin", "Boeing", "Northrop Grumman", "Raytheon", "RTX", "General Dynamics", "L3Harris",
    "BAE Systems", "Honeywell", "General Electric", "GE", "GE Aerospace", "GE HealthCare", "GE Vernova",
    "3M", "Caterpillar", "Deere", "John Deere", "Emerson", "Rockwell Automation", "Eaton", "ABB",
    "Schneider Electric", "Cummins", "Parker Hannifin", "Carrier", "Otis", "Johnson Controls",
    # Autos, energy, telecom
    "General Motors", "GM", "Ford", "Toyota", "Honda", "Stellantis", "Rivian", "ExxonMobil", "Exxon Mobil",
    "Chevron", "Shell", "BP", "ConocoPhillips", "Schlumberger", "SLB", "Duke Energy", "NextEra Energy",
    "AT&T", "Verizon", "T-Mobile", "Comcast", "Charter Communications", "Disney", "Walt Disney",
    "Warner Bros. Discovery", "Paramount",
    # Retail, consumer, logistics
    "Walmart", "Target", "Costco", "Home Depot", "The Home Depot", "Lowe's", "Best Buy", "Kroger",
    "Procter & Gamble", "P&G", "PepsiCo", "Coca-Cola", "Nike", "Starbucks", "McDonald's", "Unilever",
    "Nestle", "Mars", "Kraft Heinz", "General Mills", "Colgate-Palmolive", "Estee Lauder", "L'Oreal",
    "FedEx", "UPS", "United Parcel Service", "Delta Air Lines", "United Airlines", "American Airlines",
    "Southwest Airlines", "Marriott", "Hilton",
    # Health and pharma
    "Johnson & Johnson", "Pfizer", "Merck", "AbbVie", "Eli Lilly", "Bristol Myers Squibb", "Amgen",
    "Gilead", "Moderna", "Regeneron", "Novartis", "Roche", "Genentech", "AstraZeneca", "GSK", "Sanofi",
    "Medtronic", "Abbott", "Thermo Fisher Scientific", "Danaher", "Stryker", "Boston Scientific",
    "UnitedHealth Group", "Optum", "CVS Health", "Elevance Health", "Cigna", "Humana", "McKesson",
    "Cardinal Health", "Kaiser Permanente",
]

_SUFFIXES = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company",
             "plc", "lp", "llp", "group", "holdings", "the", "sa", "ag", "nv", "gmbh"}


def norm(name: str) -> str:
    """Lowercase words with punctuation, '&'-joins and legal suffixes dropped."""
    s = (name or "").lower().replace("&", " ").replace("'", "").replace("’", "")
    words = [w for w in re.split(r"[^a-z0-9]+", s) if w]
    while words and words[-1] in _SUFFIXES:
        words.pop()
    while words and words[0] == "the":
        words.pop(0)
    return " ".join(words)


def names() -> list[str]:
    saved = db.get_setting("big_companies", "") or ""
    lines = [l.strip() for l in saved.splitlines() if l.strip()]
    return lines or list(DEFAULT)


def normed_names() -> set[str]:
    return {n for n in (norm(x) for x in names()) if n}


def matches(company: str, normed: set[str]) -> bool:
    c = norm(company)
    if not c:
        return False
    words = c.split()
    return any(" ".join(words[:i]) in normed for i in range(1, len(words) + 1))
