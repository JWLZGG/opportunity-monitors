# Prediction Ingestion Summary

- Raw input parquet: `data\processed\polymarket_markets_recent.parquet`
- Cleaned market table: `data\processed\markets_recent.parquet`
- Stratified output: `data\processed\markets_recent_stratified.parquet`
- Ingestion run this command: True
- Ingestion limit: 20000
- Ingestion offset: 10000
- Raw rows: 1000
- Closed rows: 1000
- Timestamp-sane rows: 965
- Resolved rows: 964
- Volume-filtered rows: 910
- Stratified rows: 120

## Stratified Category Breakdown

| Category | Rows |
|---|---:|
| Business/Tech | 6 |
| Crypto | 22 |
| Culture/Entertainment | 21 |
| Other | 28 |
| Politics | 23 |
| Sports | 20 |
