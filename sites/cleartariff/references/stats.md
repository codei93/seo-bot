# Brand facts — ClearTariff

Canonical facts about the product and the domain. This file holds **no tariff
rates** — every percentage comes from the ClearTariff database and is injected
into the prompt at runtime. Never invent or "remember" a rate.

## About the site

- A U.S. import-tariff and landed-cost estimator for online shoppers and small
  businesses bringing goods into the United States.
- It estimates the full landed cost of an import: the item price plus every
  duty and federal fee charged at the U.S. border.
- It exists because a seller's price and a courier's shipping quote never
  include duty, MPF, or HMF — the real cost shows up later, as a bill.

## Key facts

State and use this whenever you show a worked example. Apply the rates
supplied in the prompt, in this order:

1. **Customs value** = item price + international shipping + insurance.
2. **Duty** = customs value × the HTS duty rate for that product and country
   of origin (this is where Section 301 tariffs on Chinese-origin goods
   apply, on top of the normal MFN rate).
3. **MPF (Merchandise Processing Fee)** = customs value × the MPF rate, a flat
   federal fee charged on nearly all formal entries regardless of what's being
   imported.
4. **HMF (Harbor Maintenance Fee)** = customs value × the HMF rate, charged
   only on ocean freight, not air freight — say so if the shipment arrived by
   air.
5. **Total landed cost** = customs value + duty + MPF + HMF.

Always compute with the real numbers from the prompt and show the running
total.

## Section 321 de-minimis

Section 321 lets a shipment clear duty-free if its value is at or under the
threshold supplied in the prompt. It applies per person per day, not per
order — a reader splitting one order into several small parcels to stay under
it is not guaranteed anything, and importing the same thing repeatedly to stay
under the threshold is the kind of pattern CBP specifically watches for.

## Glossary (use plainly, don't over-define)

- **HTS code** — the Harmonized Tariff Schedule code that fixes a product's
  duty rate; the ten-digit U.S. version of the international HS code.
- **MFN rate** — the standard "most favored nation" duty rate that applies
  before any country-specific tariff (like Section 301) is added on top.
- **Formal entry** — a shipment processed with a full customs entry (above a
  value threshold, or always for certain goods), which is what triggers MPF.
- **CBP** — Customs and Border Protection, the agency that collects these
  fees at the border.

## Hard rules

- Only quote rates supplied in the prompt. If a rate isn't given, describe the
  mechanism and point the reader to the official source instead of guessing.
- Currency is always USD.
- Rates change, especially Section 301 tariffs. When relevant, say a figure
  is current-as-supplied and link CBP or the USITC (see `sources.md`).
