# Problem statement

**Small brands that sell electronics and home products online find out about product faults late. The warning is already in their reviews, but nobody has time to read, count and compare them every week.**

> **How sure are we?** No brand has been interviewed yet. Who has the problem and how they work today are our best understanding, not proof. The costs below are an example to replace with a real brand's numbers.

## Who has it

**First customer:** an online brand with its own store that sells electronics, appliances or home products, has roughly 10 to 200 products, and gets a few hundred reviews a month. It is large enough that nobody reads everything, and too small for an analyst or enterprise software.

| Person | What they need |
|---|---|
| Founder or product head (likely buyer) | Which fault to fix first, with proof to show the factory or supplier |
| Customer experience lead (likely daily user) | To spot a pattern before tickets and returns pile up |
| Quality or sourcing manager | Exact complaints, products and dates |

**Not a fit yet:** brands with very few reviews per product, or whose reviews are mostly not in English.

## How they handle it today

| Today | Where it falls short |
|---|---|
| Read 1 and 2 star reviews when there is time | Misses faults in 3 to 5 star reviews. Nobody knows if the number is normal |
| Tag them in a spreadsheet | Slow, inconsistent between people, and stops in busy weeks |
| Wait for tickets and returns | By then the faulty stock has been sold |
| Paste reviews into a chatbot | Gives a summary, but no steady count, comparison with last year or follow-up |
| Buy a tool | Our December 2026 research found Amazon seller tools at about $79 to $299 a month, and enterprise tools estimated at $25,000 to $30,000 a year |

## What it costs

**Reading time is the small cost. Selling a faulty product for longer is the big one.** The example uses made-up inputs:

| | Assumption | Cost a month |
|---|---|---|
| **Reading by hand** | 500 reviews × 30 seconds = about 4 hours, at ₹400 an hour | **about ₹1,700** |
| **A fault nobody has noticed** | 1,000 units sold a month, 5 in every 100 extra come back = 50 returns, at ₹1,350 each (₹350 handling + ₹1,000 lost on the item) | **₹67,500** |

So in this example, noticing one fault a month earlier is worth about 40 months of reading time. That means CXPilot should be sold on **catching faults earlier**, not on saving time.

Two costs are left out because we can't size them yet:
- **Lost sales from a lower rating.** A Harvard study of Seattle restaurants on Yelp linked one extra star to 5 to 9% more revenue. Restaurants are not electronics, so treat it as a hint only.
- **Support time and warranty replacements.**

## What a good answer looks like

- Tells a brand about a rising fault within a month of it starting, with the reviews as proof
- Stays quiet when there is too little data
- Ends in one decision with an owner and a date
- Takes less than 15 minutes a week

These are targets, not results.

## What to ask the first five brands

1. Tell me about the last product fault you found. How did you find out, and how long had it been happening?
2. What did it cost in returns, replacements and lost stock?
3. Who reads your reviews, how often, and where do they write it down?
4. How many reviews do you get a month, for how many products, and in which languages?
5. Who decides what gets fixed, and what proof does the factory ask for?
6. What have you already tried or paid for?

**The idea is in trouble if** most of them already find faults within a week or two, or cannot name a fault that cost them real money.

## Sources

- Tool prices: [research report](research/research_report.md), section 1. Enterprise prices are third-party estimates.
- ₹350 handling: based on a modelled ₹350 for a failed delivery on a ₹1,200 order, credited to [ClickPost](https://www.clickpost.ai/blog/refund-return-policy-statistics-india). A customer return may cost more or less. Seen in search results only; open the page before quoting it.
- Ratings and revenue: Michael Luca, "Reviews, Reputation, and Revenue: The Case of Yelp.com", [Harvard Business School, 2011](https://www.library.hbs.edu/working-knowledge/the-yelp-factor-are-consumer-reviews-good-for-business). Also seen in search results only.
- Everything marked as an assumption is ours.
