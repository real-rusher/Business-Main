# EU Design Search & Watch

Search registered EU designs by product, Locarno class, owner, date or status. Check a whole product list in one run, get only new and changed designs on a schedule, and keep an eye on expiry dates.

The data comes from the official Design Search API of the European Union Intellectual Property Office (EUIPO), not from scraping its website.

> **Independent tool.** Not affiliated with or endorsed by EUIPO. Results are not legal advice and do not show that a design is free to use.

## What you can do

| Mode | Use it to |
| --- | --- |
| **Search** | Find registered designs for one or more product terms, merged into one list |
| **Batch** | Check up to 100 product terms in one run, with results grouped by term |
| **Watch** | Receive only designs that are new or have changed since the last run |
| **Portfolio** | List the designs of an owner, soonest expiry first, with renewal status |

Typical users are online sellers and product developers who research a product before launch, IP firms that monitor a product field, and companies that track their own designs or those of competitors.

## How to start

1. Choose a mode.
2. Enter product terms as the register names them, for example `table lamp` or `drinking bottles`.
3. Narrow the search with a Locarno class, owner, date or status if you like.
4. Run the Actor and export the results as JSON, CSV or Excel, or read them through the API.

### Search for products

```json
{
    "mode": "search",
    "productTerms": ["table lamp"],
    "locarnoClasses": ["26.05"],
    "registeredFrom": "2024-01-01",
    "maxResults": 50
}
```

### Check a product list

```json
{
    "mode": "batch",
    "productTerms": ["drinking bottles", "phone cases", "desk organisers"],
    "maxResultsPerTerm": 10
}
```

The run summary lists the total number of matches for every term, including terms without any match. A design that matches several terms appears under each of them and is charged once.

### Watch a product field or a competitor

```json
{
    "mode": "watch",
    "watchName": "Lamps",
    "locarnoClasses": ["26.05"]
}
```

Create a [schedule](https://docs.apify.com/platform/schedules) for this input, for example once a week.

- The first run saves the starting point and returns no rows. Turn on **Report existing designs in the first run** to receive them as well.
- Later runs return new designs and designs whose status, dates, owner, representative or class has changed. `changedFields` and `previousValues` show what is different.
- A known design is also checked when it no longer matches your filters, for example after it was surrendered.
- Designs that did not fit your result or spending limit are kept for the next run.
- A watch can cover up to 5,000 designs. Keep its name and filters the same in every run.

### Track expiry dates

```json
{
    "mode": "portfolio",
    "applicantNames": ["Example Lighting GmbH"],
    "expiringWithinDays": 180
}
```

## Output

One row per design. The values below are invented and only show the format.

```json
{
    "designNumber": "012345678-0001",
    "productTerms": ["Table lamps"],
    "locarnoClasses": ["26.05"],
    "verbalElement": null,
    "applicantNames": ["Example Lighting GmbH"],
    "applicantIds": ["1001"],
    "representativeNames": ["Sample IP Partners"],
    "status": "REGISTERED_AND_FULLY_PUBLISHED",
    "statusDate": null,
    "applicationDate": "2024-01-10",
    "registrationDate": "2024-01-12",
    "expiryDate": "2029-01-10",
    "daysUntilExpiry": 744,
    "renewalStatus": null,
    "representationType": "STATIC",
    "viewCount": null,
    "thumbnailUrl": null,
    "officialUrl": "https://euipo.europa.eu/eSearch/#details/designs/012345678-0001",
    "matchedTerms": ["table lamp"],
    "changeType": null,
    "changedFields": [],
    "previousValues": null,
    "retrievedAt": "2026-12-28T09:00:00Z"
}
```

`verbalElement`, `statusDate`, `renewalStatus` and `viewCount` need **Add full details**, which is always on in portfolio mode. `thumbnailUrl` needs **Save preview images**.

Every run also writes a `SUMMARY` record to its key-value store with the total matches per term, status counts and watch statistics.

## Pricing

You pay per result. Searches without matches and watch runs without changes cost only the start fee.

| Event | Price |
| --- | --- |
| Run start | $0.005 |
| Design delivered (search, batch, portfolio) | $0.009 |
| New or changed design (watch) | $0.02 |
| Preview image | $0.002 |

Example: a batch run that delivers 200 designs without images costs $1.805. You can set a maximum cost for every run, and the Actor stops cleanly when it is reached.

## Good to know

- **EU register only.** National designs, US design patents and unregistered designs are not included.
- **Text search only.** The Actor finds designs by their data. It does not compare pictures.
- **Product terms matter.** Owners choose the product name when they file. Try several terms, or search by Locarno class to see a whole product group.
- **Unpublished designs.** Owners can postpone publication for up to 30 months. Such designs may be missing or incomplete.
- **Privacy.** Designer names, addresses and contact data are not part of the output. Owners can be private persons, so please follow the data protection rules that apply to you.

## FAQ

**Can I use the result as a clearance search?**
No. It is a starting point for research. A legal assessment needs a qualified professional.

**Where do I find the right Locarno class?**
Search for a similar product and look at `locarnoClasses` in the result, or use the EUIPO tool [DesignClass](https://euipo.europa.eu/designclass/).

**Why does my watch say that its filters have changed?**
A watch compares like with like. Use a new watch name for new filters, or turn on **Reset watch** for one run.

**Something does not work or a feature is missing?**
Please open an issue in the **Issues** tab.
