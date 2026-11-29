"""Build a 'second database' to catch hard-coding: same schema, different data.

    python eval/make_variant_db.py claims.duckdb /tmp/variant.duckdb --shift-days 200

Changes: all dates shifted; provider and doctor ids renumbered; VN claims re-priced in a new currency (THB, rate 25,
same SGD value); 1,000 extra stale versions (older load, wrong amount) that must be ignored; provider type codes
stored without leading zeros in lookup. Answers in SGD must be identical in shape, only shifted in time.
"""
import argparse, os
import duckdb

ap = argparse.ArgumentParser()
ap.add_argument("src"); ap.add_argument("dst"); ap.add_argument("--shift-days", type=int, default=200)
ap.add_argument("--mess", action="store_true", help="also inject data problems the agent has never seen (one+ per dimension)")
a = ap.parse_args()
if os.path.exists(a.dst):
    os.remove(a.dst)
con = duckdb.connect(a.dst)
con.execute(f"ATTACH '{a.src}' AS s (READ_ONLY)")
sh = f"INTERVAL {a.shift_days} DAY"
con.execute("CREATE TABLE lookup AS SELECT type, CASE WHEN type = 'PROVIDER_TYPE' THEN CAST(CAST(value AS INT) AS VARCHAR) ELSE value END AS value, descr FROM s.lookup")
con.execute("CREATE TABLE provider AS SELECT provider_id + 1000 AS provider_id, name, type, country_code, region FROM s.provider")
con.execute("CREATE TABLE doctor AS SELECT doctor_id + 500 AS doctor_id, name, specialty FROM s.doctor")
con.execute("CREATE TABLE ref_icd AS SELECT * FROM s.ref_icd")
con.execute("CREATE TABLE drug AS SELECT * FROM s.drug")
con.execute(f"""CREATE TABLE claim AS
  SELECT c.claim_id,
         CASE WHEN c.provider_id = 0 THEN 0 ELSE c.provider_id + 1000 END AS provider_id,
         CASE WHEN try_cast(c.doctor_id AS BIGINT) BETWEEN 1 AND 499 THEN CAST(try_cast(c.doctor_id AS BIGINT) + 500 AS VARCHAR) ELSE c.doctor_id END AS doctor_id,
         CAST(c.visit_date + {sh} AS DATE) AS visit_date,
         c.approved_on + {sh} AS approved_on, c.rejected_on + {sh} AS rejected_on, c.voided_on + {sh} AS voided_on,
         CASE WHEN p.country_code = 'VN' AND c.currency_code = 'SGD' THEN 'THB' ELSE c.currency_code END AS currency_code,
         CASE WHEN p.country_code = 'VN' AND c.currency_code = 'SGD' THEN 25.0 ELSE c.currency_rate END AS currency_rate,
         CAST(CASE WHEN p.country_code = 'VN' AND c.currency_code = 'SGD' THEN c.claim_amt * 25 ELSE c.claim_amt END AS DECIMAL(18,2)) AS claim_amt,
         CAST(CASE WHEN p.country_code = 'VN' AND c.currency_code = 'SGD' THEN c.grand_total * 25 ELSE c.grand_total END AS DECIMAL(18,2)) AS grand_total,
         c.visit_type, c.loaded_at + {sh} AS loaded_at
  FROM s.claim c LEFT JOIN s.provider p ON p.provider_id = c.provider_id""")
con.execute("""INSERT INTO claim
  SELECT claim_id, provider_id, doctor_id, visit_date, NULL, NULL, NULL, currency_code, currency_rate,
         claim_amt * 3, grand_total * 3, visit_type, loaded_at - INTERVAL 30 DAY
  FROM (SELECT * FROM claim QUALIFY row_number() OVER (PARTITION BY claim_id ORDER BY loaded_at) = 1)
  WHERE claim_id % 60 = 0""")
con.execute("CREATE TABLE claim_diagnosis AS SELECT * FROM s.claim_diagnosis")
con.execute("CREATE TABLE claim_drug AS SELECT * FROM s.claim_drug")
if a.mess:
    # consistency: duplicate doctor records whose names differ only by case/punctuation; some claims point to them
    con.execute("""INSERT INTO doctor SELECT doctor_id + 1000, lower(replace(name, 'Dr ', 'dr. ')) || ' ', specialty
                   FROM doctor WHERE doctor_id IN (510, 520, 530, 540, 550)""")
    con.execute("""UPDATE claim SET doctor_id = CAST(CAST(doctor_id AS BIGINT) + 1000 AS VARCHAR)
                   WHERE doctor_id IN ('510', '520', '530', '540', '550') AND claim_id % 3 = 0""")
    # validity: a provider type code that is not in the lookup
    con.execute("UPDATE provider SET type = 301 WHERE provider_id IN (1100, 1101, 1102, 1103, 1104)")
    # validity: a new placeholder for missing doctors
    con.execute("UPDATE claim SET doctor_id = 'N/A' WHERE claim_id % 397 = 0")
    # validity (format): lower-case country codes on a few providers
    con.execute("UPDATE provider SET country_code = lower(country_code) WHERE provider_id IN (1200, 1201, 1202)")
    # uniqueness: exact duplicate drug lines
    con.execute("INSERT INTO claim_drug SELECT * FROM claim_drug WHERE claim_id % 500 = 0")
    # completeness: zero exchange rates on claims that were never approved
    con.execute("UPDATE claim SET currency_rate = 0 WHERE approved_on IS NULL AND claim_id % 211 = 0")
print(con.execute("SELECT count(*), min(visit_date), max(visit_date), count(DISTINCT currency_code) FROM claim").fetchone())
