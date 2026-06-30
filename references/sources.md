# Sources — external-link allow-list

The **only** external URLs the bot may link to. Authoritative customs/revenue
authorities and trade bodies. The loader (`references.py → pick_sources`) reads this
file, matches the `## <Country>` section by name or ISO code, and always adds the
`## Global` entries as fallback. Each line is a markdown link; the link text is the
suggested anchor.

Format (one per line, inside a country or Global section):
`- [Anchor text](https://example.gov) — short note`

## Global

- [World Customs Organization](https://www.wcoomd.org) — international customs standards
- [World Trade Organization tariffs](https://www.wto.org/english/tratop_e/tariffs_e/tariffs_e.htm) — global tariff reference
- [UNCTAD](https://unctad.org) — trade and development data
- [World Bank — trade](https://www.worldbank.org/en/topic/trade) — trade and tariff data

## Kenya (KE)

- [Kenya Revenue Authority](https://www.kra.go.ke) — customs and duty in Kenya
- [KRA customs valuation](https://www.kra.go.ke/individual/customs-border-control) — import procedures

## Nigeria (NG)

- [Nigeria Customs Service](https://www.customs.gov.ng) — customs duty in Nigeria
- [Federal Inland Revenue Service](https://www.firs.gov.ng) — VAT and federal taxes

## Ghana (GH)

- [Ghana Revenue Authority](https://gra.gov.gh) — customs and import duty in Ghana

## South Africa (ZA)

- [South African Revenue Service](https://www.sars.gov.za) — customs and excise
- [SARS customs](https://www.sars.gov.za/customs-and-excise/) — import duty and VAT

## Uganda (UG)

- [Uganda Revenue Authority](https://www.ura.go.ug) — customs and import duty

## Tanzania (TZ)

- [Tanzania Revenue Authority](https://www.tra.go.tz) — customs and duty

## Rwanda (RW)

- [Rwanda Revenue Authority](https://www.rra.gov.rw) — customs and import duty

## Egypt (EG)

- [Egyptian Customs Authority](https://www.customs.gov.eg) — customs tariffs
