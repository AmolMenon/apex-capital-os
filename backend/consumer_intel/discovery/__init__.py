"""Autonomous consumer-review discovery and Apify collection.

Staged: (1) brand, product, profile and listing discovery (Apify Google Search + website crawl, plus
analyst inputs); (2) source selection and collection planning; (3) Apify collection jobs with hard
record, runtime and spend limits; (4) platform-specific normalisation into the common review schema,
de-duplication through the consumer-intelligence pipeline; (5) analysis and the Consumer
Intelligence Report.

Collection modes, recorded on every run, job and review:
  live  real Apify API calls (requires APIFY_API_TOKEN and an explicit spend confirmation)
  mock  the same code path against a recorded/synthetic Apify transport (development/test only;
        every record is labelled synthetic)
"""
