# How the forecast works

This page explains the method in plain words. The worked example is Lazy Mike's Delicatessen in Falls Church, Virginia, where the
engine was built and tested. All results are shown as percentages; no sales figures from that restaurant are published.

## What it forecasts

For each of the next 21 days: net sales and the number of checks (guest orders), each with an 80% range. When hourly sales are
supplied, each day is also split into breakfast, lunch, afternoon and dinner. When labor hours are supplied, it also estimates staff
hours by job.

## What it learns from

- **Your own history only.** Each restaurant is trained on its own data. Nothing is pooled across restaurants.
- **The calendar:** weekday, time of year, federal and state holidays, and the days around them.
- **Weather:** temperature, rain and snow for your map position. For the next 7 days it uses the latest weather forecast; after
  that it uses 10-year normals for the date.
- **Special dates you supply:** school days off, early dismissals, local events. Each label becomes its own input.

The learning method is LightGBM, a gradient-boosted tree model. It is a common, well-tested method for tables of numbers. Version 0.4.0
uses small trees (at most 7 branch-ends each), which held up better than larger trees on about two years of one restaurant's data.

## Why sales and checks get separate models

Sales and check counts do not move together. The average check changes with catering orders, group orders and the season, and
weather affects the number of guests more than the size of each order. At Lazy Mike's, weather helped most for check counts, and
snow already on the ground mattered more than the day it fell. A separate model for each keeps one from blurring the other.

## Why labor hours are not an input

Labor is something the forecast is used to plan, so it cannot also be a reason for the forecast. Past labor hours mostly reflect how
the restaurant chose to staff, not how busy it was going to be. Using them as an input would teach the model to repeat old staffing
choices. Labor hours are produced as an output instead: hours used per unit of business on similar days, applied to the forecast.
They mirror how the restaurant has staffed, not an ideal staffing rule.

## The honesty test

Before showing any accuracy number, the engine replays the past. It stands on a past day, uses only what was known on that day,
forecasts the next 3 weeks, and compares the forecast with what really happened. It repeats this from many start days across the
past months (up to 6 in the browser app, set by `backtestDays`).

Two details keep the test honest:

1. **Real past weather forecasts.** For the first 7 days of each test forecast, it uses the weather forecasts that were actually
   issued at the time (Open-Meteo's archive of past forecast runs), not the weather that turned out to happen. Using hindsight
   weather made Lazy Mike's results look 0.1 to 0.3 points better than they really were.
2. **A fair comparison.** Every result is shown next to a simple 4-week average: the same weekday averaged over the last 4 weeks.
   If the model cannot beat that, it says so.

The headline number is the **typical miss**: the total of all misses divided by the total actual sales (also called WAPE). A typical
miss of 8% means that across the test, forecasts were off by 8% of sales on average.

### Lazy Mike's results (version 0.4.0)

Backtest over November 2025 to November 2026, 122 forecast start days:

| | Model | 4-week average |
|---|---|---|
| Net sales, 10 days ahead | 8.0% | 9.5% |
| Net sales, schedule week (days 14 to 20) | 9.1% | 11.5% |
| Checks, schedule week | 9.0% | 11.0% |
| Labor hours, schedule week | 4.8% | not applicable |

Version 0.4.0 was chosen by tuning on November 2024 to May 2026 only. It was then checked once on June to November 2026, months the
tuning never saw. On those months, the schedule-week miss fell from 7.88% to 7.53% for sales and from 7.29% to 6.91% for checks,
compared with the previous version. The gain is real but small.

## The 80% ranges

Each forecast comes with a range meant to contain the real number on about 8 days out of 10. The width comes from the model's own
recent misses in the honesty test: the most recent 120 days of results, for each lead time. Ranges are re-set each run, so they widen
when business is unsettled and narrow when it is steady.

At Lazy Mike's, when ranges were set only from results known at each forecast start, 81.6% of days landed inside on average over June
to November 2026.

## Special days

Some days behave unlike any normal day: Thanksgiving week, Easter, Mother's and Father's Day, the Super Bowl, Halloween, Christmas Eve,
New Year's Eve, the Saturday before a Monday holiday, and December 20 to 31. On these, the model is blended 50/50 with how the same day
went in past years. At Lazy Mike's this cut the Thanksgiving-week miss from 11.4% to 9.3%. Holidays themselves are left to the model,
because blending made them worse.

## What helped and what did not (Lazy Mike's)

- **School calendars helped.** Weekday school days off ran about 7.6% higher in daily sales. Wednesdays when the local middle and high
  schools let out at 12:30 ran about 19% higher at lunch, while elementary-only early releases ran about 12% lower. Five school inputs
  cut the schedule-week miss from 9.62% to 9.40%.
- **Other local events did not.** City events and pro sports did not improve the forecast, so they are left out.
- **Same-day re-forecasting did not reliably help.** Carrying the morning's pace into the afternoon did not beat the original plan in a
  held-out test.

## Limits

- One-off events (a big catering order, a closure, road work) are invisible unless you add them as special dates.
- The special-day list was chosen on the same two years it was tested on, so real gains may be a little smaller.
- About a year of history is needed to see every season once. Six months is the minimum; results with less than a year are rougher.
- The forecast is a planning aid, not a guarantee.
