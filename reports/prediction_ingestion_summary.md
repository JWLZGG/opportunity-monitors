# Prediction Ingestion Summary

- Raw input parquet: `data\processed\polymarket_markets_recent.parquet`
- Cleaned market table: `data\processed\markets_recent.parquet`
- Stratified output: `data\processed\markets_recent_stratified.parquet`
- Ingestion run this command: True
- Ingestion limit: 20000
- Ingestion offset: 10000
- Raw rows: 500
- Closed rows: 500
- Timestamp-sane rows: 489
- Resolved rows: 489
- Volume-filtered rows: 470
- Stratified rows: 120

## Stratified Category Breakdown

| Category | Rows |
|---|---:|
| Business/Tech | 5 |
| Crypto | 21 |
| Culture/Entertainment | 8 |
| Other | 30 |
| Politics | 36 |
| Sports | 20 |
