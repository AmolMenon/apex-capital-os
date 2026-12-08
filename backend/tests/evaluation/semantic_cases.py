"""Labelled synthetic claim/quote pairs for the semantic support check (M7). Fictional companies only.

Each case: (claim, quote, expected verdict, category). DEV was used while writing the rules; HELDOUT was written at
the same time, before the rules were run against it, and was not used to tune them. Thresholds (declared before the
first run, in docs/SEMANTIC_VALIDATION.md): verdict accuracy >= 0.80 on DEV and >= 0.70 on HELDOUT, and no case whose
quote supports the claim may be judged "contradicts" (a false contradiction removes good evidence).
"""

DEV = [
    # supports, including paraphrase
    ("Revenue grew 98% in FY2025", "Revenue grew 98% in FY2025 to 3.6 million", "supports", "plain"),
    ("Sales doubled in FY2025", "Revenue grew from 1.8M in FY2024 to 3.6M in FY2025", "supports", "paraphrase"),
    ("The business loses money", "The company recorded a net loss of 0.9M", "supports", "paraphrase"),
    ("All products are made by one co-packer", "All Brightleaf products are manufactured by a single co-packer",
     "supports", "plain"),
    ("Repeat customers were 17,980 in FY2025", "4: Repeat customers | 8400 | 17980", "supports", "table"),
    ("Revenue grew 98% with no paid marketing", "Revenue grew 98% in FY2025", "supports", "negation_elsewhere"),
    ("Revenue grew", "We set up a new warehouse and revenue grew", "supports", "phrasal"),
    ("Brightleaf holds 12% share of oat snacks", "Brightleaf holds 12% of the oat snack market", "supports",
     "same_subject"),
    ("There is no customer concentration", "No customer accounts for more than 8% of revenue", "supports",
     "both_negated"),
    ("The company has no debt", "The company has no borrowings or other debt", "supports", "both_negated"),
    ("Gross margin improved to 42%", "Gross margin rose from 38% to 42%", "supports", "paraphrase"),
    ("The founders previously built a snack brand", "Maya Chen previously built and sold a snack brand",
     "supports", "plain"),
    # found by the workflow tests (M7 integration): a comparison is not a trend
    ("The independent source sizes oat snack sales lower, at 5.1B",
     "US oat-based snack sales were 5.1B in 2024, growing 9% a year", "supports", "comparative_vs_trend"),
    ("Our price is higher than Oatful's", "Oatful's price fell 10%", "supports", "comparative_vs_trend"),
    # contradicts: negation
    ("Revenue grew in FY2025", "Revenue did not grow in FY2025", "contradicts", "negation"),
    ("Brightleaf holds a patent on its oat process", "Brightleaf holds no patent on its oat process",
     "contradicts", "negation"),
    ("Revenue is recurring", "Revenue is non-recurring", "contradicts", "negation_prefix"),
    ("The retailer renewed the contract", "The retailer has not renewed the contract", "contradicts", "negation"),
    ("The accounts were audited", "The accounts were not audited", "contradicts", "negation"),
    # contradicts: direction / antonyms
    ("Churn fell in FY2025", "Churn rose sharply in FY2025", "contradicts", "direction"),
    ("Customer acquisition cost decreased", "Customer acquisition cost increased by 20%", "contradicts", "direction"),
    ("The net loss narrowed", "The net loss widened in FY2025", "contradicts", "width"),
    ("The company is profitable", "The company made a net loss of 0.9M", "contradicts", "result"),
    ("Contribution margin is positive", "Contribution margin was negative in FY2024", "contradicts", "sign"),
    ("The supply contract is signed", "The supply contract is unsigned", "contradicts", "status"),
    ("Order volume is above plan", "Order volume is below plan", "contradicts", "position"),
    # misleading: subject / period
    ("Revenue grew 30% in FY2025", "The snack category grew 30% in FY2025", "misleading", "subject"),
    ("Our CAC is 25 dollars", "Industry average CAC is 25 dollars", "misleading", "subject"),
    ("Revenue was 3.6M in FY2025", "Revenue was 3.6M in FY2024", "misleading", "period"),
    ("Repeat rate was 31% in 2025", "Repeat rate was 31% in 2023", "misleading", "period"),
    ("Gross margin is 45%", "Competitors report gross margins of 45%", "misleading", "subject"),
    # qualified
    ("Brightleaf launched in Tesco", "Brightleaf plans to launch in Tesco next year", "qualified", "forward"),
    ("Revenue reached 5 million", "Revenue is expected to reach 5 million", "qualified", "forward"),
    ("All products are made by PackRight Foods", "Some products are made by PackRight Foods", "qualified", "scope"),
    ("Every store reorders monthly", "A few stores reorder monthly", "qualified", "scope"),
    ("The retailer will list the range", "The retailer signed a letter of intent to list the range", "qualified",
     "forward"),
    # unrelated
    ("Customers are fiercely loyal to the brand", "Gross margin was 42% in FY2024", "unrelated", "unrelated"),
    ("The team has deep retail experience", "Orders grew to 120,000 in FY2025", "unrelated", "unrelated"),
    # found in the Brightleaf acceptance re-run (2026-12-08): a claim about "a competitor" is about the named
    # competitor its quote reports, not another entity
    ("A competitor cut prices by 10%", "Oatful cut prices by 10% in Q3 2025 in its two largest grocery accounts",
     "supports", "generic_competitor"),
    ("Rivals are discounting to win grocery shelf space", "Graze is discounting to win grocery shelf space",
     "supports", "generic_competitor"),
    ("A competitor cut prices by 10% while customers report buying mainly on price",
     "Oatful cut prices by 10% in Q3 2025 in its two largest grocery accounts", "supports", "generic_competitor"),
    ("The CEO's category-management background is relevant to grocery expansion",
     "Maya Chen (CEO) spent eight years as snacks category manager at FreshMart, a regional grocery chain",
     "supports", "hyphenated_subject"),
]

HELDOUT = [
    ("Net revenue retention was 128%", "Net revenue retention | 128%", "supports", "table"),
    ("The company spent 1.2 million on marketing", "Marketing spend was 1.2M in FY2025", "supports", "paraphrase"),
    ("Payback period is 14 months", "Payback period is 14 months.", "supports", "plain"),
    ("Active customers reached 58,000", "Active customers | 30000 | 58000", "supports", "table"),
    ("Returns were 4.1% of orders", "Returns and refunds were 4.1% of orders in FY2025", "supports", "plain"),
    ("The company does not own a factory", "Brightleaf owns no manufacturing facilities", "supports",
     "both_negated"),
    ("Monthly burn is about 75,000", "Net burn averaged 75,000 a month over the last quarter", "supports",
     "paraphrase"),
    ("Customers keep coming back", "Repeat purchase rate was 31%", "supports", "paraphrase"),
    ("The product won a retail award", "The oat bar won the 2025 Grocer award", "supports", "plain"),
    ("Revenue declined in FY2025", "Revenue fell 12% in FY2025", "supports", "paraphrase"),
    ("The co-packer contract renews annually", "The contract with PackRight renews every year", "supports",
     "paraphrase"),
    ("Subscriptions grew", "Subscriptions did not grow", "contradicts", "negation"),
    ("The trademark is registered", "The trademark is not yet registered", "contradicts", "negation"),
    ("The brand is profitable", "The brand is loss-making", "contradicts", "result"),
    ("Average order value increased", "Average order value decreased to 24.6", "contradicts", "direction"),
    ("The cash balance improved", "The cash balance deteriorated over the year", "contradicts", "direction"),
    ("The audit is complete", "The audit is pending", "contradicts", "status"),
    ("The majority of sales are online", "A minority of sales are online", "contradicts", "share"),
    ("Brightleaf's sales are growing", "Brightleaf's sales are no longer growing", "contradicts", "negation"),
    ("Revenue grew 40%", "Oatly grew revenue 40% last year", "misleading", "other_entity"),
    ("Our retention is 85%", "The sector median retention is 85%", "misleading", "subject"),
    ("Orders were 120,000 in FY2025", "Orders were 120,000 in FY2023", "misleading", "period"),
    ("CAC is 30 dollars", "Typical CAC in the category is 30 dollars", "misleading", "subject"),
    ("The market is 1.8 billion", "The serviceable market is 1.8 billion", "supports", "same_subject"),
    ("The company is in 400 stores", "The company aims to be in 400 stores by 2026", "qualified", "forward"),
    ("Margins improved", "Margins could improve if costs fall", "qualified", "forward"),
    ("All customers rate the product highly", "Most customers rate the product highly", "qualified", "scope"),
    ("Retailers always reorder", "Retailers sometimes reorder", "qualified", "scope"),
    ("The round is closed", "The round is subject to due diligence", "qualified", "forward"),
    ("The founder is an experienced CFO", "Customer research shows price matters most", "unrelated", "unrelated"),
    ("Shelf life is nine months", "Packaging costs rose 8% in FY2025", "unrelated", "unrelated"),
]

# conflicting citations: (quotes cited together, whether they conflict)
CONFLICT_CASES = [
    (["Revenue rose in FY2025", "Revenue fell in FY2025"], True),
    (["The contract is signed", "The contract is unsigned"], True),
    (["Gross margin was 42%", "Revenue grew 98%"], False),
    (["Active customers grew to 58,000", "Active customers grew from 30,000"], False),
    (["The audit is complete", "The audit is pending"], True),
    (["Repeat rate improved", "Repeat rate worsened"], True),
]

# BLIND: written after DEV and HELDOUT had been used to fix rules, and run once without changes to the rules. Its
# first-run score is the honest estimate recorded in docs/SEMANTIC_VALIDATION.md.
BLIND = [
    ("Wholesale revenue grew 25%", "Wholesale revenue grew 25% year on year", "supports", "plain"),
    ("The company employs 42 people", "Headcount was 42 at year end", "supports", "paraphrase"),
    ("The lease is not renewable", "The warehouse lease cannot be renewed", "supports", "both_negated"),
    ("Online orders rose in FY2025", "Online orders increased 30% in FY2025", "supports", "paraphrase"),
    ("Inventory days are 45", "Inventory days | 52 | 45", "supports", "table"),
    ("The board approved the budget", "The board has approved the FY2026 budget", "supports", "plain"),
    ("Discounting is not used", "We do not run discounts or promotions", "supports", "both_negated"),
    ("Freight costs fell", "Freight costs rose 15% after the carrier change", "contradicts", "direction"),
    ("The company is cash-flow positive", "Operating cash flow was negative in every quarter", "contradicts", "sign"),
    ("The patent was granted", "The patent application was rejected", "contradicts", "status"),
    ("Customers renewed their subscriptions", "Customers did not renew their subscriptions", "contradicts",
     "negation"),
    ("Stock-outs decreased", "Stock-outs increased in the second half", "contradicts", "direction"),
    ("The distributor agreement is active", "The distributor agreement expired in March", "contradicts", "status"),
    ("Gross margin is above 40%", "Gross margin is below 40%", "contradicts", "position"),
    ("Average basket size is 31 dollars", "Average basket size across the category is 31 dollars", "misleading",
     "subject"),
    ("Brightleaf's CAC was 22 dollars in FY2025", "Brightleaf's CAC was 22 dollars in FY2023", "misleading", "period"),
    ("Our NPS is 61", "The industry benchmark NPS is 61", "misleading", "subject"),
    ("Revenue grew 55%", "Graze grew revenue 55% in its last fiscal year", "misleading", "other_entity"),
    ("The retailer listed the range", "The retailer is expected to list the range in spring", "qualified", "forward"),
    ("The company raised 3 million", "The company is in talks to raise 3 million", "qualified", "forward"),
    ("Every SKU is profitable", "Several SKUs are profitable", "qualified", "scope"),
    ("Margins will improve", "Margins might improve if volumes grow", "qualified", "forward"),
    ("The CEO previously ran a dairy brand", "Shelf life is twelve months", "unrelated", "unrelated"),
    ("Customer satisfaction is high", "Freight costs rose 15%", "unrelated", "unrelated"),
]
