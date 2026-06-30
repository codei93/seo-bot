# Brand facts — DutyPricing

Canonical facts about the product and the domain. These ground the writing. This
file holds **no tax rates** — every percentage comes from the DutyPricing database
and is injected into the prompt at runtime. Never invent or "remember" a rate.

## What DutyPricing is

- A cross-border customs-duty calculator for African countries.
- It estimates the full landed cost of importing a product: the price plus every
  tax and charge that applies on arrival.
- It exists because the sticker price is never the real price — duty, VAT, excise,
  and levies are added at the border, and most buyers find out too late.

## The landed-cost formula

State and use this whenever you show a worked example. Apply the rates supplied in
the prompt, in this order:

1. **Customs value (CIF)** = item price + international shipping + insurance.
2. **Import duty** = CIF × import-duty rate.
3. **Excise** (if any) = (CIF + duty) × excise rate.
4. **VAT base** = CIF + duty + excise. VAT is charged on the duty-inclusive value,
   not the bare item price — this surprises first-time importers.
5. **VAT** = VAT base × VAT rate.
6. **Levies** (e.g. import declaration / railway development levy) = CIF × levy rate.
7. **Total landed cost** = CIF + duty + excise + VAT + levies.

Always compute with the real numbers from the prompt and show the running total.

## De-minimis

The de-minimis threshold is the value below which a shipment is exempt from duty
(and sometimes VAT). It is supplied per country in the prompt. If it is zero, say
there is no de-minimis relief — every import is taxable from the first unit of value.

## Glossary (use plainly, don't over-define)

- **CIF** — Cost, Insurance, Freight: the customs value duty is calculated on.
- **HS code** — the international tariff code that fixes a product's duty rate.
- **Duty-inclusive value** — CIF plus duty; the base VAT is charged on.
- **Landed cost** — the all-in cost once the item clears customs.

## Hard rules

- Only quote rates supplied in the prompt. If a rate isn't given, don't state one —
  describe the mechanism instead and point the reader to the official source.
- Currency: use the country's currency where the prompt provides it; otherwise USD.
- Rates change. When relevant, say a figure is current-as-supplied and link the
  country's customs authority (see `sources.md`).
