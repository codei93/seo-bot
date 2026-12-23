# Sources — external-link allow-list

The **only** external URLs the bot may link to. U.S. federal agencies and
trade bodies. The loader (`references.py → pick_sources`) matches the
`## <Country>` section by the import's country of origin (name or ISO code),
and always adds the `## Global` entries as fallback.

Format (one per line, inside a country or Global section):
`- [Anchor text](https://example.gov) — short note`

## Global

- [U.S. Customs and Border Protection](https://www.cbp.gov) — duty, MPF, HMF and entry rules
- [USITC Harmonized Tariff Schedule](https://hts.usitc.gov) — look up HTS duty rates
- [CBP Section 321 guidance](https://www.cbp.gov/trade/basic-import-export/internet-purchases) — the de-minimis exemption
- [Office of the U.S. Trade Representative](https://ustr.gov) — Section 301 tariff actions

## China (CN)

- [USTR Section 301 China tariffs](https://ustr.gov/issue-areas/enforcement/section-301-investigations/tariff-actions) — the added tariff list for Chinese-origin goods

## Vietnam (VN)

- [CBP country guidance — Vietnam](https://www.cbp.gov) — general import rules

## Mexico (MX)

- [USMCA / USTR Mexico](https://ustr.gov/trade-agreements/free-trade-agreements/united-states-mexico-canada-agreement) — preferential rates under USMCA
