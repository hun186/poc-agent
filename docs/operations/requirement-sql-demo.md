# Demo SQL requirement source — P0 #813

This is a test-only upstream source, not the existing Requirement control database schema or a production migration.

1. In SSMS or another SQL Server client, select an explicitly authorized **test database**. Execute `config/requirements/demo/create_requirement_demo.sql` once using an authorized DDL identity. It creates only `dbo.SRAF_Requirement_Demo` with five synthetic rows, in a transaction. Existing object: fail closed; no drop, overwrite or reseed. The final count must be five. Do not run against the production upstream database.
2. Use a separate SQL principal with SELECT on this table only for SRAF. Do not give the import identity DDL/DML privileges. Never publish the connection values, business rows or raw ODBC errors.
3. Merge the named entries from `sql_registry.requirement_demo.fragment.example.json` into the existing local SQL registry, preserving `requirement_control` and all other reviewed connections and queries. Do not replace the registry with the fragment. The deployment file may live at `config/requirements/private/sql_registry.json`; use `REQUIREMENT_SQL_REGISTRY_FILE` to select that file. Existing deployment path remains supported. The new private directory is ignored by Git. Set the referenced environment variables locally, or replace the corresponding *_env keys with direct server/database/user/password keys in the private file. Do not retain an *_env key when choosing a direct value. Keep certificate validation enabled; no public SQL connection settings or automatic TLS downgrade.
4. Create a separate import profile using `import_profile.requirement_demo.sql_rows.v1.example.json`. It uses the eight-column Excel mapping verbatim, except format=sql_rows and no worksheet. SQL DATETIME2 is interpreted as Asia/Taipei local time and normalized to UTC, as for the existing business Excel profile.
5. Use the existing authenticated Requirement APIs: create profile, create version, approve/enable under the existing superuser gate; create a disabled SQL source using `source.requirement_demo.example.json` after replacing the profile ID. Preview through the source preview API with no uploaded file. Review five accepted rows and zero rejected rows before explicitly enabling and committing. No automatic activation or scheduled execution from this setup. Use a dedicated test source/Requirement Set, never the live membership.
6. Compare the resulting canonical snapshot against the same rows exported to XLSX. SQL registry SELECT uses the full demo table, in stable ITEMNO order. For real upstream data, separately verify schema, timezone, full-snapshot versus delta policy, row and byte bounds, source-read timeout and failure handling. Never silently truncate an authoritative snapshot or interpret a failed read as an empty set.

## Go-live order

- Demo real SQL acceptance; bounded read and failure handling; refresh/import before scheduled execution with immutable snapshot binding.
- Product P2.2 source/preview/commit and schedule configuration; preserve existing Worker and authorization contracts.
- Minimal authorized control panel and scheduled Word output monitoring.
- Multi-item unattended FULL_LIVE E2E, recovery, retry policy and separate go-live authorization. ARC remains in maintenance; all #614 and deployment gates retained.

The regression exercises mapping and SQL adapter contract using synthetic DB-API rows; it is not a live SQL test, a deployment, or proof of automated report completion.
