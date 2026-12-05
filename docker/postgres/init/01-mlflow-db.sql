-- Runs once, on first initialisation of the Postgres volume.
-- MLflow metadata lives in its own database; the agent ledger (Gate 6) uses `nvda`.
CREATE DATABASE mlflow OWNER nvda;
