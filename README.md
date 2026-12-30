Status: IN PROGRESS

# RouteScore

**Live demo:** [routescore.adibeldada.com](https://routescore.adibeldada.com)

## Overview
RouteScore tracks how reliable Hamilton's HSR buses really are. Every minute, it collects live bus data from the City of Hamilton and compares where buses actually are against where the schedule says they should be. Over time, it builds a reliability history for every route, stop, and hour of the day, so riders can see things like "Route 51 is late 38% of the time between 8 and 9am." It also catches "ghost buses," trips that were scheduled but never showed up, and alerts riders when their usual bus is running badly.

## Features

### Core (in progress)
- Collect live HSR bus data every minute
- Compare actual vs. scheduled arrival times using the city's on-time definition (no more than 2 min early or 5 min late)
- Reliability stats by route, stop, and hour of day
- Ghost bus detection: scheduled trips that never appeared
- Public dashboard showing the most and least reliable routes
- Subscribe to a route or stop and get email alerts when it's running late or cancelled

### Planned
- Delay prediction using historical data
- Weekly reliability report by email
- Weather impact on delays
- Live map of buses
- Comparison with the city's official on-time numbers

## Tech Stack

### In use
- Language: Python
- Compute: AWS Lambda (fetch every minute, process every hour, API)
- Scheduling: Amazon EventBridge
- Storage: Amazon S3 (raw feed snapshots + hourly arrivals)
- Database: Amazon DynamoDB (running reliability totals by route, stop, hour and day)
- API: Amazon API Gateway (REST, throttled)
- Frontend: HTML/CSS/JavaScript + Chart.js, hosted on S3 + CloudFront
- Domain + HTTPS: AWS Certificate Manager, Cloudflare DNS
- Infrastructure as Code: AWS CDK (Python)

### Planned
- Messaging: Amazon SQS
- Alerts: Amazon SNS
- Testing: pytest, moto (mocked AWS services)
- CI/CD: GitHub Actions

## Data retention
- Raw feed snapshots (`raw/`): deleted automatically after 90 days (S3 lifecycle rule)
- Hourly arrivals (`arrivals/`): kept permanently (~1.5 GB/year)
- Reliability totals (DynamoDB): kept permanently; they're running counts, so the table stays small

## Data Source
Contains information licensed under the Open Government Licence – City of Hamilton. Uses the HSR GTFS schedule and GTFS-Realtime feeds.
Not affiliated with the City of Hamilton or the HSR.

## Roadmap

### ✅ v0.1: Live data collection
- [x] Fetch live HSR trip updates every minute (Lambda + EventBridge)
- [x] Save raw feed snapshots to S3
- [x] Load route and stop names from the static schedule (routes.txt, stops.txt)

### ✅ v0.2: Delay tracking
- [x] Find each bus's final arrival at each stop from saved snapshots
- [x] Calculate how late each bus is at each stop
- [x] Classify arrivals as early, on time, or late (city definition: max 2 min early, 5 min late)
- [x] Run hourly as a batch Lambda and save results to S3

### ✅ v0.3: Reliability stats
- [x] On-time % per route
- [x] On-time % per stop
- [x] On-time % by hour of day (e.g. rush hour vs. evening)
- [x] Daily summaries so stats build up over time
- [x] Store on-time % totals in DynamoDB
- [x] Skip arrivals with no scheduled time (placeholder zero times)

Known issues, STATUS: ✅ **Fixed**
- Arrivals with no scheduled time (`scheduled_time = 0`) are counted as on time, which inflates on-time %
- Stats start from Oct 21; backfill of saved arrivals since Oct 15 still to do

### ✅ v0.4: Public dashboard
- [x] API backend (api.py): route, day, home, leaderboard, stop lookups + request routing
- [x] Deploy API (Lambda + API Gateway, CDK)
- [x] Route and stop names in the API (from routes.txt / stops.txt)
- [x] Route leaderboard: most and least reliable routes
- [x] Route picker with hour-by-hour reliability table
- [x] Stop search with autocomplete (all 2,353 stops)
- [x] Stop lookup: show a picked stop's on-time numbers
- [x] Hour-by-hour chart (Chart.js)
- [x] Day picker: how a route did on a specific day
- [x] Deploy frontend (S3 + CloudFront, HTTPS)

### v0.5: Trends over time + schedule changes
- [x] Refresh route and stop names from the city's latest schedule (keep old IDs, add new ones)
- [x] Auto-download the city's schedule daily (Lambda + S3), so new routes and stops get names without a redeploy
- [x] API reads route and stop names from S3 instead of files bundled with the code
- [ ] Group stats by route number instead of route ID, so a route keeps one history across schedule changes (important)
- [ ] Monthly totals per route (`ROUTE#num / MONTH#YYYY-MM`) 
- [ ] Monthly rush-hour totals per route (`ROUTE#num / MONTH#YYYY-MM#HOUR#HH`)
- [ ] Rebuild all stats from saved arrivals (backfill, timed to finish between hourly runs), need to update backfill.py
- [ ] API: route stats for a chosen month
- [ ] Dashboard: month picker and month-vs-month comparison (e.g. fall vs. winter rush hour)

### v0.6: Quality
- [ ] Unit tests (pytest) for delay and stats logic
- [ ] AWS tests with mocked services (moto)
- [ ] GitHub Actions CI
- [ ] Automatic deployment with AWS CDK

### v0.7: Ghost buses
- [ ] Load scheduled trips from the static schedule (stop_times.txt, trips.txt)
- [ ] Detect scheduled trips that never appeared
- [ ] Ghost bus count per route on the dashboard

### v0.8: Alerts
- [ ] Subscribe to a route or stop by email
- [ ] Get alerted when your bus is running late or cancelled (SNS)

### v0.9: Fault tolerance
- [ ] Queue between fetching and processing (SQS), so one failing doesn't break the other
- [ ] Retry failed processing and capture bad data (dead-letter queue)
- [ ] Make hourly processing retry-safe (no double counting if a run is retried)
- [ ] Detect feed outages and mark gaps clearly instead of skewing stats
- [ ] Handle known feed quirks: duplicate trips, placeholder zero offsets
- [ ] Catch arrivals that happen in the last minute of an hour (load the previous hour's last snapshot)

### v0.10: Rider experience
- [ ] Mobile-friendly dashboard
- [ ] Live map of buses
- [ ] Compare with the city's official on-time numbers

### v1.0: Stable release
- [ ] Runs for a full month without manual fixes
- [ ] Monitoring: get notified if data collection stops (CloudWatch alarms)
- [ ] Architecture diagram and screenshots in README
- [ ] Runs within AWS free usage limits

### Future ideas
- [ ] Delay prediction from historical data
- [ ] Weather impact on delays (needs v0.5 monthly data)
- [ ] Weekly reliability report by email
- [ ] "Get there on time": which bus to take to arrive on time 95% of the time