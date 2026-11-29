"""Data dictionary: ONLY what the brief states about the schema (section 4 and 5.1). No findings about any data.

Semantic types drive which quality checks audit() runs:
  key            intended unique identifier of the table
  ref            reference to another table's key (see REFERENCES)
  code           a code decoded through the lookup table (lookup type given when the brief names it)
  name           human-readable name of an entity
  event_date     the business date of the event (time windows apply to it)
  timestamp      a status timestamp
  load_timestamp when the row was loaded (the brief: visits can be edited after they are loaded)
  amount         money in the currency named by `currency` (column), converted with `rate` (column)
  rate           exchange rate: units of local currency per 1 SGD
  currency       ISO currency code
  quantity, text plain values
"""

TABLES = {
    "claim": {
        "description": "One visit to a medical provider. Visits can be edited after they are loaded.",
        "intended_key": ["claim_id"],
        "columns": {
            "claim_id": {"type": "key", "meaning": "claim identifier"},
            "provider_id": {"type": "ref", "meaning": "provider of the visit"},
            "doctor_id": {"type": "ref", "meaning": "treating doctor (stored as string)"},
            "visit_date": {"type": "event_date", "meaning": "date of the visit; time windows apply to it"},
            "approved_on": {"type": "timestamp", "nullable": True, "meaning": "approval time"},
            "rejected_on": {"type": "timestamp", "nullable": True, "meaning": "rejection time"},
            "voided_on": {"type": "timestamp", "nullable": True, "meaning": "void (cancellation) time"},
            "currency_code": {"type": "currency", "meaning": "currency of the visit"},
            "currency_rate": {"type": "rate", "meaning": "units of local currency per 1 SGD"},
            "claim_amt": {"type": "amount", "currency": "currency_code", "rate": "currency_rate",
                          "meaning": "net claim amount, local currency (the 'claim amount')"},
            "grand_total": {"type": "amount", "currency": "currency_code", "rate": "currency_rate",
                            "meaning": "gross total incl. tax, local currency"},
            "visit_type": {"type": "code", "lookup": "VISIT_TYPE", "meaning": "visit type code"},
            "loaded_at": {"type": "load_timestamp", "meaning": "load timestamp"},
        },
    },
    "provider": {
        "description": "Medical provider.",
        "intended_key": ["provider_id"],
        "columns": {
            "provider_id": {"type": "key", "meaning": "provider identifier"},
            "name": {"type": "name", "meaning": "provider name"},
            "type": {"type": "code", "lookup": "PROVIDER_TYPE", "meaning": "provider type code"},
            "country_code": {"type": "text", "meaning": "2-letter country code"},
            "region": {"type": "code", "meaning": "region code"},
        },
    },
    "doctor": {
        "description": "Doctor.",
        "intended_key": ["doctor_id"],
        "columns": {
            "doctor_id": {"type": "key", "meaning": "doctor identifier"},
            "name": {"type": "name", "meaning": "doctor name"},
            "specialty": {"type": "code", "lookup": "SPECIALTY", "meaning": "specialty code"},
        },
    },
    "claim_diagnosis": {
        "description": "Diagnoses of a claim. diagnosis_note (free text, sensitive) is never available.",
        "intended_key": ["claim_id", "icd_id"],
        "columns": {
            "claim_id": {"type": "ref", "meaning": "claim"},
            "icd_id": {"type": "ref", "nullable": True, "meaning": "diagnosis code (nullable)"},
        },
    },
    "claim_drug": {
        "description": "Drug lines of a claim.",
        "intended_key": None,
        "columns": {
            "claim_id": {"type": "ref", "meaning": "claim"},
            "drug_id": {"type": "ref", "meaning": "drug"},
            "qty": {"type": "quantity", "meaning": "quantity"},
            "cost": {"type": "amount", "currency": "claim.currency_code", "rate": "claim.currency_rate",
                     "meaning": "line-level cost, local currency of the claim"},
        },
    },
    "ref_icd": {
        "description": "Diagnosis code list.",
        "intended_key": ["icd_id"],
        "columns": {
            "icd_id": {"type": "key", "meaning": "diagnosis identifier"},
            "icd_code": {"type": "text", "meaning": "diagnosis code"},
            "descr": {"type": "text", "meaning": "description"},
        },
    },
    "drug": {
        "description": "Drug list.",
        "intended_key": ["drug_id"],
        "columns": {
            "drug_id": {"type": "key", "meaning": "drug identifier"},
            "name": {"type": "name", "meaning": "drug name"},
            "type": {"type": "code", "lookup": "DRUG_TYPE", "meaning": "drug type code"},
        },
    },
    "lookup": {
        "description": "Code descriptions: type (e.g. PROVIDER_TYPE, VISIT_TYPE, SPECIALTY, DRUG_TYPE), value (code as text), descr.",
        "intended_key": ["type", "value"],
        "columns": {
            "type": {"type": "text", "meaning": "code family"},
            "value": {"type": "text", "meaning": "code as text"},
            "descr": {"type": "text", "meaning": "description"},
        },
    },
}

# Intended relationships (the brief: "intended relationships only; not a guarantee about the data").
REFERENCES = [
    ("claim.provider_id", "provider.provider_id"),
    ("claim.doctor_id", "doctor.doctor_id"),
    ("claim_diagnosis.claim_id", "claim.claim_id"),
    ("claim_diagnosis.icd_id", "ref_icd.icd_id"),
    ("claim_drug.claim_id", "claim.claim_id"),
    ("claim_drug.drug_id", "drug.drug_id"),
]

BUSINESS_NOTES = [
    "A claim is one visit to a medical provider. Amounts are stored in the currency of the visit.",
    "Claim amount means the net amount (claim_amt), not the gross total.",
    "A claim is approved when approved_on is set and voided_on is not set; rejected_on does not change that. "
    "Approved claims are the ones we pay; voided claims are cancelled. There is no status column.",
    "Visits can be edited after they are loaded.",
    "No declared primary keys or constraints: relationships are intended, not guaranteed.",
]

NOT_IN_DATABASE = ["patients or members (no id, age, gender)", "policies, plans, premiums, benefits",
                   "payments or payment dates", "forecasts or anything after the as-of date",
                   "exchange rates other than currency_rate on each claim", "diagnosis note text (protected)"]


def column_meta(table: str, column: str) -> dict:
    return TABLES.get(table, {}).get("columns", {}).get(column, {})
