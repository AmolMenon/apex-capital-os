# Unresolved label mappings (Step 2.1, synthetic packs)

Row labels that carry values but match no taxonomy alias (taxonomy `consumer-1.0.0`). Nothing was mapped by similarity: each needs an analyst decision (map to a line item and optional channel, ignore, or leave unmapped) through `POST /api/v2/decisions/{id}/finance/label-mappings`, which records the reason and applies at the next ingestion.

| Document | Label as written | Normalised label | Value cells | Rows | Why it is unresolved |
|---|---|---|---|---|---|
| Tamarind_Trail_MIS_FY2026.xlsx | Influencer barter (non-cash) | `influencer barter non cash` | 6 | Monthly MIS!row 22 | non-cash item; not a defined cost line |
| Tamarind_Trail_MIS_FY2026.xlsx | Orders | `orders` | 6 | Monthly MIS!row 32 | ambiguous: placed, dispatched, delivered or kept orders |
| Kesar_Glow_Channel_PnL_Q2FY26.xlsx | Amount settled | `amount settled` | 3 | Settlement M1!row 7 | settlement cash line (not a P&L line) |
| Kesar_Glow_Channel_PnL_Q2FY26.xlsx | Commission | `commission` | 3 | Settlement M1!row 4 | generic 'commission' (marketplace commission? sales commission?) |
| Kesar_Glow_Channel_PnL_Q2FY26.xlsx | TCS withheld | `tcs withheld` | 3 | Settlement M1!row 5 | statutory withholding (TCS) in a settlement report; mapped in the reconciliation step |
| Kesar_Glow_Channel_PnL_Q2FY26.xlsx | TDS u/s 194-O | `tds u s 194 o` | 3 | Settlement M1!row 6 | statutory withholding (TDS) in a settlement report; mapped in the reconciliation step |
| Kesar_Glow_Channel_PnL_Q2FY26.xlsx | Freight to platform warehouses - Marketplace M2 | `freight to platform warehouses marketplace m2` | 1 | Channel P&L!row 15 | inbound freight to a sell-in platform: no taxonomy alias |
| Banyan_Brew_MIS_FY25.xlsx | Intercompany sales | `intercompany sales` | 1 | MIS!row 5 | intercompany elimination item |
| Banyan_Brew_MIS_FY25.xlsx | Revenue (before scheme reclassification) | `revenue before scheme reclassification` | 1 | MIS!row 3 | qualified revenue (before trade-scheme reclassification): the qualifier is kept, so it is not mapped to net revenue |
| Banyan_Brew_MIS_FY25.xlsx | Secondary sales | `secondary sales` | 1 | GT summary!row 5 | distributor secondary sales (sell-through), not company revenue |
| Indigo_Loom_FY25_Financials.xlsx | Sales per sq ft | `sales per sq ft` | 1 | Store metrics!row 4 | productivity ratio with no taxonomy item |

Total unresolved labels: 11.
