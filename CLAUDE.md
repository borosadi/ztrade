# Repository guidance

The [README](README.md) is the setup and operations reference. Keep the CLI and Airflow on the same application services. Every order must have a persisted decision, authorization and reservation. Keep provider access and model loading out of DAG parsing. Preserve historical inputs and database tables when migrating. Use synthetic or mocked data in automated tests. Paper execution requires explicit operator configuration.
