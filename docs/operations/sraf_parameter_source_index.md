# SRAF 參數原始碼索引

由 `python -m tools.sraf_parameter_inventory` 產生。維運語意、先後順序與設定指引見 [參數盤點與操作契約](sraf_parameter_inventory.md)。

共 **227** 個名稱有固定鍵的讀取位置。下表保留不同模組各自的回預設值。分類供查閱；路徑確認涵蓋已核對的入口。索引中的其餘讀取點維持待確認。執行時的動態鍵、結構化設定和硬編碼上限另由人工清冊記錄。

## 基本設定（7）

| 參數 | 路徑狀態 | 讀取位置／該處預設 |
| --- | --- | --- |
| `REPORT_EV_NOTE_CHAR_LIMIT` | 使用中 | [agent/report_agent.py#L552](../../agent/report_agent.py#L552)（`_generate_report_from_payload`，未提供於此處） |
| `REPORT_EV_NOTE_TOTAL_BUDGET` | 使用中 | [agent/report_agent.py#L578](../../agent/report_agent.py#L578)（`_generate_report_from_payload`，未提供於此處） |
| `REPORT_EV_TITLE_CHAR_LIMIT` | 使用中 | [agent/report_agent.py#L553](../../agent/report_agent.py#L553)（`_generate_report_from_payload`，未提供於此處） |
| `REPORT_JOBS_MAX_ACTIVE` | 使用中 | [sra_api/routers/report_jobs.py#L57](../../sra_api/routers/report_jobs.py#L57)（`_max_active_jobs`，'0'） |
| `REPORT_MAX_EVIDENCE_SNIPS` | 使用中 | [agent/report_agent.py#L430](../../agent/report_agent.py#L430)（`_generate_report_from_payload`，未提供於此處）<br>[sra_api/services/sraf_nround_claimed_job_runner.py#L437](../../sra_api/services/sraf_nround_claimed_job_runner.py#L437)（`execute_claimed_nround_job.generate`，未提供於此處） |
| `REPORT_MAX_EVIDENCE_SNIPS_FRONTEND` | 使用中 | [agent/report_agent.py#L441](../../agent/report_agent.py#L441)（`_generate_report_from_payload`，未提供於此處） |
| `SESSION_MAX_TURNS` | 使用中 | [agent/agent.py#L26](../../agent/agent.py#L26)（`模組載入`，'60'）<br>[sra_api/services/sessions.py#L71](../../sra_api/services/sessions.py#L71)（`模組載入`，'20'） |

## 檢索與報告進階設定（61）

| 參數 | 路徑狀態 | 讀取位置／該處預設 |
| --- | --- | --- |
| `DATA_AGENT_MODEL_ID` | 路徑待確認 | [agent/data_agent/types.py#L24](../../agent/data_agent/types.py#L24)（`from_env`，未提供於此處） |
| `DATA_AGENT_TOOL_CHOICE` | 路徑待確認 | [agent/data_agent/types.py#L27](../../agent/data_agent/types.py#L27)（`from_env`，未提供於此處） |
| `DOCX_STYLE_REF_MAX_CHARS` | 路徑待確認 | [sra_api/core/presenters/docx/config.py#L21](../../sra_api/core/presenters/docx/config.py#L21)（`load_docx_config_from_env`，'2000'） |
| `DOCX_STYLE_REF_MAX_DOCS` | 路徑待確認 | [sra_api/core/presenters/docx/config.py#L20](../../sra_api/core/presenters/docx/config.py#L20)（`load_docx_config_from_env`，'5'） |
| `ES_INDEX` | 路徑待確認 | [agent/es/es_client.py#L192](../../agent/es/es_client.py#L192)（`init_index_cache`，由程式計算或繼承）<br>[agent/external_capabilities.py#L744](../../agent/external_capabilities.py#L744)（`resolve_environment_plan`，未提供於此處）<br>[data_ingestion/sql_to_es/ingest_sql.py#L345](../../data_ingestion/sql_to_es/ingest_sql.py#L345)（`bulk_insert_sql_from_config`，未提供於此處）<br>[data_ingestion/txt_to_es/ingest_txt.py#L239](../../data_ingestion/txt_to_es/ingest_txt.py#L239)（`main`，未提供於此處） |
| `ES_LIVE_CHECK` | 路徑待確認 | [agent/es/mapping_health.py#L118](../../agent/es/mapping_health.py#L118)（`startup_mapping_check_enabled`，未提供於此處）<br>[sra_api/core/settings.py#L65](../../sra_api/core/settings.py#L65)（`模組載入`，'0'） |
| `ES_SERVICE_TOKEN` | 路徑待確認 | [agent/es/mapping_health.py#L125](../../agent/es/mapping_health.py#L125)（`_build_probe_es`，未提供於此處） |
| `ES_STARTUP_MAPPING_CHECK` | 路徑待確認 | [agent/es/mapping_health.py#L113](../../agent/es/mapping_health.py#L113)（`startup_mapping_check_enabled`，未提供於此處）<br>[run_sra_api.sh#L8](../../run_sra_api.sh#L8)（`啟動腳本`，'1'） |
| `ES_STARTUP_MAPPING_CHECK_TIMEOUT` | 路徑待確認 | [agent/es/mapping_health.py#L161](../../agent/es/mapping_health.py#L161)（`run_startup_es_mapping_check`，未提供於此處） |
| `KEYWORD_EXTRACTION_MAX_CHARS` | 路徑待確認 | [agent/es/query_terms.py#L18](../../agent/es/query_terms.py#L18)（`模組載入`，'6000'） |
| `LLM_CURRENT_TIMEZONE` | 路徑待確認 | [agent/llm_utils/ollama_client.py#L325](../../agent/llm_utils/ollama_client.py#L325)（`call_llm`，未提供於此處）<br>[agent/refiners/query_refiner.py#L55](../../agent/refiners/query_refiner.py#L55)（`_time_reference`，未提供於此處） |
| `MANUAL_SYNONYMS_DIR` | 路徑待確認 | [agent/es/synonyms/manual.py#L80](../../agent/es/synonyms/manual.py#L80)（`load_manual_synonyms`，程式字串（值不列出））<br>[shared/runtime_provenance.py#L72](../../shared/runtime_provenance.py#L72)（`manual_synonym_files`，程式字串（值不列出）） |
| `PURE_LLM_TIMEOUT` | 路徑待確認 | [agent/agent.py#L49](../../agent/agent.py#L49)（`模組載入`，180.0） |
| `QUERY_REFINER_MODEL_ID` | 路徑待確認 | [agent/config/query_refiner_settings.py#L35](../../agent/config/query_refiner_settings.py#L35)（`load_report_refiner_config`，未提供於此處）<br>[agent/refiners/query_refiner.py#L23](../../agent/refiners/query_refiner.py#L23)（`模組載入`，未提供於此處） |
| `QUERY_REFINER_REPORT_ENABLED` | 依模式啟用 | [agent/config/query_refiner_settings.py#L30](../../agent/config/query_refiner_settings.py#L30)（`load_report_refiner_config`，'0'）<br>[agent/refiners/query_refiner.py#L20](../../agent/refiners/query_refiner.py#L20)（`模組載入`，'0'） |
| `QUERY_REFINER_REPORT_MAX_CONTEXT_CHARS` | 路徑待確認 | [agent/config/query_refiner_settings.py#L44](../../agent/config/query_refiner_settings.py#L44)（`load_report_refiner_config`，'4000'） |
| `QUERY_REFINER_REPORT_MODEL_ID` | 路徑待確認 | [agent/config/query_refiner_settings.py#L34](../../agent/config/query_refiner_settings.py#L34)（`load_report_refiner_config`，未提供於此處） |
| `QUERY_REFINER_REPORT_TIMEOUT` | 依模式啟用 | [agent/config/query_refiner_settings.py#L40](../../agent/config/query_refiner_settings.py#L40)（`load_report_refiner_config`，由程式計算或繼承） |
| `QUERY_REFINER_REPORT_USE_CONTEXT` | 路徑待確認 | [agent/config/query_refiner_settings.py#L43](../../agent/config/query_refiner_settings.py#L43)（`load_report_refiner_config`，'1'） |
| `QUERY_REFINER_TRACE_VERBOSE` | 路徑待確認 | [agent/refiners/query_refiner.py#L30](../../agent/refiners/query_refiner.py#L30)（`模組載入`，'0'） |
| `REPORT_EVIDENCE_REVIEW_MODEL_ID` | 路徑待確認 | [agent/report_agent.py#L666](../../agent/report_agent.py#L666)（`_generate_report_from_payload`，未提供於此處） |
| `REPORT_EV_FIELD_SELECTOR_MODE` | 依模式啟用 | [agent/external_capabilities.py#L712](../../agent/external_capabilities.py#L712)（`resolve_environment_plan`，'rules'）<br>[agent/report_agent.py#L288](../../agent/report_agent.py#L288)（`_candidate_selection_settings`，'rules'）<br>[agent/report_agent.py#L614](../../agent/report_agent.py#L614)（`_generate_report_from_payload`，'rules'）<br>[agent/utils/evidence_pack.py#L266](../../agent/utils/evidence_pack.py#L266)（`pack_ev_for_llm`，程式字串（值不列出）） |
| `REPORT_FIELD_SELECTOR_MAX_FIELDS` | 路徑待確認 | [agent/report_agent.py#L618](../../agent/report_agent.py#L618)（`_generate_report_from_payload`，'10'） |
| `REPORT_FIELD_SELECTOR_MODEL_ID` | 路徑待確認 | [agent/external_capabilities.py#L713](../../agent/external_capabilities.py#L713)（`resolve_environment_plan`，未提供於此處）<br>[agent/report_agent.py#L616](../../agent/report_agent.py#L616)（`_generate_report_from_payload`，未提供於此處） |
| `REPORT_FIELD_SELECTOR_TIMEOUT` | 路徑待確認 | [agent/report_agent.py#L617](../../agent/report_agent.py#L617)（`_generate_report_from_payload`，'60'） |
| `REPORT_JOBS_DB_PATH` | 路徑待確認 | [sra_api/main.py#L182](../../sra_api/main.py#L182)（`lifespan`，程式字串（值不列出）） |
| `REPORT_JOBS_REPORTS_ROOT` | 路徑待確認 | [sra_api/main.py#L183](../../sra_api/main.py#L183)（`lifespan`，程式字串（值不列出）） |
| `REPORT_JOBS_SQLITE_BUSY_TIMEOUT_MS` | 路徑待確認 | [sra_api/main.py#L182](../../sra_api/main.py#L182)（`lifespan`，'5000'） |
| `REPORT_LLM_TIMEOUT` | 使用中 | [agent/report_config.py#L31](../../agent/report_config.py#L31)（`_report_timeout`，未提供於此處） |
| `ROUTER_CURRENT_MAX_CHARS` | 路徑待確認 | [agent/routing.py#L54](../../agent/routing.py#L54)（`模組載入`，'6000'） |
| `ROUTER_HISTORY_MAX_CHARS` | 路徑待確認 | [agent/routing.py#L57](../../agent/routing.py#L57)（`模組載入`，'1500'） |
| `ROUTER_LLM_TIMEOUT` | 路徑待確認 | [agent/routing.py#L37](../../agent/routing.py#L37)（`模組載入`，120.0） |
| `ROUTER_MODEL_ID` | 路徑待確認 | [agent/routing.py#L16](../../agent/routing.py#L16)（`模組載入`，未提供於此處） |
| `SRAF_DEEP_ADAPTIVE_ENABLED` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L125](../../sra_api/services/sraf_deep_startup_config.py#L125)（`load_deep_startup_config`，'0'） |
| `SRAF_DEEP_ADAPTIVE_GRANT_FILE` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L134](../../sra_api/services/sraf_deep_startup_config.py#L134)（`load_deep_startup_config`，未提供於此處） |
| `SRAF_DEEP_ADAPTIVE_INDEX_GRANTS` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L130](../../sra_api/services/sraf_deep_startup_config.py#L130)（`load_deep_startup_config`，'0'） |
| `SRAF_DEEP_CHAT_AUTO_ENABLED` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L117](../../sra_api/services/sraf_deep_startup_config.py#L117)（`load_deep_startup_config`，'0'） |
| `SRAF_DEEP_ES_CA_CERT` | 路徑待確認 | [sra_api/services/sraf_deep_es_connection.py#L76](../../sra_api/services/sraf_deep_es_connection.py#L76)（`build_deep_es_connection`，未提供於此處） |
| `SRAF_DEEP_MAX_ACTIVE_JOBS` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L109](../../sra_api/services/sraf_deep_startup_config.py#L109)（`load_deep_startup_config`，未提供於此處） |
| `SRAF_DEEP_NUM_CTX` | 依模式啟用 | [sra_api/services/sraf_deep_startup_config.py#L115](../../sra_api/services/sraf_deep_startup_config.py#L115)（`load_deep_startup_config`，未提供於此處） |
| `SRAF_DEEP_OLLAMA_ENDPOINT` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L111](../../sra_api/services/sraf_deep_startup_config.py#L111)（`load_deep_startup_config`，未提供於此處） |
| `SRAF_DEEP_OWNER_GRANTS_JSON` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L97](../../sra_api/services/sraf_deep_startup_config.py#L97)（`load_deep_startup_config`，未提供於此處） |
| `SRAF_DEEP_PLANNER_MODEL` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L112](../../sra_api/services/sraf_deep_startup_config.py#L112)（`load_deep_startup_config`，未提供於此處） |
| `SRAF_DEEP_REPORT_ENABLED` | 依模式啟用 | [sra_api/services/sraf_deep_startup_config.py#L91](../../sra_api/services/sraf_deep_startup_config.py#L91)（`load_deep_startup_config`，'0'） |
| `SRAF_DEEP_REPORT_MODEL` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L114](../../sra_api/services/sraf_deep_startup_config.py#L114)（`load_deep_startup_config`，未提供於此處） |
| `SRAF_DEEP_SEMANTIC_MODEL` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L113](../../sra_api/services/sraf_deep_startup_config.py#L113)（`load_deep_startup_config`，未提供於此處） |
| `SRAF_DEEP_STARTUP_FAILURE_POLICY` | 路徑待確認 | [sra_api/main.py#L126](../../sra_api/main.py#L126)（`lifespan`，'fail_startup'） |
| `SRAF_EVIDENCE_RESCUE` | 路徑待確認 | [agent/adaptive_retrieval/arc_ordinary_pit_replay.py#L54](../../agent/adaptive_retrieval/arc_ordinary_pit_replay.py#L54)（`_compatible`，''）<br>[agent/es/arc_ordinary_a6_binding.py#L56](../../agent/es/arc_ordinary_a6_binding.py#L56)（`_compatible`，''）<br>[agent/es/evidence_core/arc_a9_batch_runner.py#L69](../../agent/es/evidence_core/arc_a9_batch_runner.py#L69)（`run_private_batch`，'0'）<br>[agent/es/evidence_core/arc_a9_frozen_report_pair.py#L53](../../agent/es/evidence_core/arc_a9_frozen_report_pair.py#L53)（`run_frozen_report_pair`，'0'）<br>[agent/es/evidence_core/arc_a9_zero_strict_report_pair.py#L47](../../agent/es/evidence_core/arc_a9_zero_strict_report_pair.py#L47)（`run_zero_strict_report_pair`，'0'）<br>[agent/es/evidence_core/builder.py#L214](../../agent/es/evidence_core/builder.py#L214)（`build_hits_and_evidence`，''）<br>[sra_api/routers/system_settings.py#L99](../../sra_api/routers/system_settings.py#L99)（`模組載入`，未提供於此處） |
| `SRAF_EVIDENCE_SHARED_SOURCE_BUDGET` | 路徑待確認 | [agent/adaptive_retrieval/arc_ordinary_pit_replay.py#L55](../../agent/adaptive_retrieval/arc_ordinary_pit_replay.py#L55)（`_compatible`，''）<br>[agent/es/arc_ordinary_a6_binding.py#L57](../../agent/es/arc_ordinary_a6_binding.py#L57)（`_compatible`，''）<br>[agent/es/evidence_core/builder.py#L169](../../agent/es/evidence_core/builder.py#L169)（`build_hits_and_evidence`，未提供於此處） |
| `SRAF_EVIDENCE_SOURCE_REFILL` | 路徑待確認 | [agent/es/evidence_core/builder.py#L386](../../agent/es/evidence_core/builder.py#L386)（`build_hits_and_evidence`，''） |
| `SRAF_EVIDENCE_VALID_FAIR_BUDGET` | 路徑待確認 | [agent/es/evidence_core/builder.py#L170](../../agent/es/evidence_core/builder.py#L170)（`build_hits_and_evidence`，未提供於此處） |
| `SRAF_REPORT_DIVERSE_EVIDENCE` | 依模式啟用 | [agent/report_agent.py#L295](../../agent/report_agent.py#L295)（`_candidate_selection_settings`，未提供於此處）<br>[agent/report_agent.py#L412](../../agent/report_agent.py#L412)（`_generate_report_from_payload`，未提供於此處）<br>[sra_api/routers/system_settings.py#L103](../../sra_api/routers/system_settings.py#L103)（`模組載入`，未提供於此處） |
| `SRAF_REPORT_EVIDENCE_REVIEW` | 依模式啟用 | [agent/report_agent.py#L289](../../agent/report_agent.py#L289)（`_candidate_selection_settings`，'off'）<br>[agent/utils/report_evidence_review.py#L235](../../agent/utils/report_evidence_review.py#L235)（`review_report_evidence`，'off'） |
| `SRAF_REPORT_REVIEW_BATCH_CHARS` | 路徑待確認 | [agent/utils/report_evidence_review.py#L247](../../agent/utils/report_evidence_review.py#L247)（`review_report_evidence`，'24000'） |
| `SRAF_REPORT_REVIEW_BATCH_ITEMS` | 路徑待確認 | [agent/utils/report_evidence_review.py#L239](../../agent/utils/report_evidence_review.py#L239)（`review_report_evidence`，'125'） |
| `SRAF_REPORT_REVIEW_MAX_CALLS` | 路徑待確認 | [agent/utils/report_evidence_review.py#L243](../../agent/utils/report_evidence_review.py#L243)（`review_report_evidence`，'4'） |
| `SRAF_TOPIC_MATCH_ADAPTIVE` | 路徑待確認 | [agent/adaptive_retrieval/arc_ordinary_pit_replay.py#L53](../../agent/adaptive_retrieval/arc_ordinary_pit_replay.py#L53)（`_compatible`，'off'）<br>[agent/arc_config_doctor.py#L116](../../agent/arc_config_doctor.py#L116)（`configuration_report`，'off'）<br>[agent/data_agent/runtime.py#L316](../../agent/data_agent/runtime.py#L316)（`run_data_agent`，'off'）<br>[agent/es/arc_ordinary_a6_binding.py#L55](../../agent/es/arc_ordinary_a6_binding.py#L55)（`_compatible`，'off'）<br>[agent/es/evidence_core/arc_a9_batch_runner.py#L68](../../agent/es/evidence_core/arc_a9_batch_runner.py#L68)（`run_private_batch`，'off'）<br>[agent/es/evidence_core/arc_a9_frozen_report_pair.py#L52](../../agent/es/evidence_core/arc_a9_frozen_report_pair.py#L52)（`run_frozen_report_pair`，'off'）<br>[agent/es/evidence_core/arc_a9_zero_strict_report_pair.py#L46](../../agent/es/evidence_core/arc_a9_zero_strict_report_pair.py#L46)（`run_zero_strict_report_pair`，'off'）<br>[agent/es/evidence_core/builder.py#L215](../../agent/es/evidence_core/builder.py#L215)（`build_hits_and_evidence`，'off'） |
| `STYLE_MAX_DOCS` | 路徑待確認 | [agent/style_agent.py#L16](../../agent/style_agent.py#L16)（`模組載入`，'8'） |
| `STYLE_MAX_DOC_CHARS` | 路徑待確認 | [agent/style_agent.py#L17](../../agent/style_agent.py#L17)（`模組載入`，'4000'） |
| `STYLE_MODEL_ID` | 路徑待確認 | [agent/style_agent.py#L20](../../agent/style_agent.py#L20)（`模組載入`，未提供於此處） |
| `TOPIC_LLM_URL` | 依模式啟用 | [agent/arc_config_doctor.py#L66](../../agent/arc_config_doctor.py#L66)（`configuration_report`，未提供於此處）<br>[agent/es/arc_bilingual_shadow.py#L41](../../agent/es/arc_bilingual_shadow.py#L41)（`observe_bilingual_proposal`，未提供於此處）<br>[agent/es/arc_llm_priority.py#L91](../../agent/es/arc_llm_priority.py#L91)（`observe_allocated_llm`，未提供於此處）<br>[agent/es/arc_strategy_shadow.py#L152](../../agent/es/arc_strategy_shadow.py#L152)（`observe_strategy`，未提供於此處）<br>[agent/es/query_terms.py#L217](../../agent/es/query_terms.py#L217)（`extract_topic_terms_llm`，未提供於此處）<br>[agent/es/query_terms.py#L267](../../agent/es/query_terms.py#L267)（`expand_synonyms_grouped_llm`，未提供於此處） |

## 部署與服務連線（121）

| 參數 | 路徑狀態 | 讀取位置／該處預設 |
| --- | --- | --- |
| `AGENT_LOG_LEVEL` | 路徑待確認 | [agent/min_agent.py#L13](../../agent/min_agent.py#L13)（`模組載入`，程式字串（值不列出）） |
| `API_IDENTITY_FILE` | 路徑待確認 | [run_sra_api.sh#L27](../../run_sra_api.sh#L27)（`啟動腳本`，程式字串（值不列出））<br>[run_sra_api.sh#L373](../../run_sra_api.sh#L373)（`啟動腳本`，None） |
| `API_LOG` | 路徑待確認 | [run_sra_api.sh#L18](../../run_sra_api.sh#L18)（`啟動腳本`，程式字串（值不列出）） |
| `API_READINESS_TIMEOUT_SECONDS` | 路徑待確認 | [run_sra_api.sh#L34](../../run_sra_api.sh#L34)（`啟動腳本`，'90'） |
| `API_STORE_DIR` | 路徑待確認 | [sra_api/services/api_state_store.py#L190](../../sra_api/services/api_state_store.py#L190)（`模組載入`，程式字串（值不列出）） |
| `API_STORE_ENABLED` | 路徑待確認 | [sra_api/services/api_state_store.py#L189](../../sra_api/services/api_state_store.py#L189)（`模組載入`，'1'） |
| `API_STORE_FILE` | 路徑待確認 | [sra_api/services/api_state_store.py#L191](../../sra_api/services/api_state_store.py#L191)（`模組載入`，程式字串（值不列出）） |
| `API_STORE_MAX_MSGS` | 路徑待確認 | [sra_api/services/api_state_store.py#L193](../../sra_api/services/api_state_store.py#L193)（`模組載入`，'200'） |
| `API_STORE_MAX_STRUCTURED_TURNS` | 路徑待確認 | [sra_api/services/api_state_store.py#L194](../../sra_api/services/api_state_store.py#L194)（`模組載入`，'50'） |
| `API_STORE_MIN_INTERVAL` | 路徑待確認 | [sra_api/services/api_state_store.py#L192](../../sra_api/services/api_state_store.py#L192)（`模組載入`，'1.0'） |
| `APP_ENV` | 使用中 | [shared/runtime_provenance.py#L98](../../shared/runtime_provenance.py#L98)（`index_config_paths`，未提供於此處）<br>[sra_api/main.py#L254](../../sra_api/main.py#L254)（`模組載入`，未提供於此處）<br>[sra_api/security/signed_urls.py#L13](../../sra_api/security/signed_urls.py#L13)（`_secret`，未提供於此處）<br>[sra_api/services/auth_support.py#L116](../../sra_api/services/auth_support.py#L116)（`_is_production_env`，未提供於此處）<br>[sra_api/services/vercel_mock_runtime.py#L33](../../sra_api/services/vercel_mock_runtime.py#L33)（`is_production_like_environment`，未提供於此處） |
| `BASE_DIR` | 路徑待確認 | [run_sra_api.sh#L6](../../run_sra_api.sh#L6)（`啟動腳本`，程式字串（值不列出）） |
| `CORS_ALLOWED_ORIGINS` | 路徑待確認 | [sra_api/main.py#L253](../../sra_api/main.py#L253)（`模組載入`，''） |
| `DOC_FOLLOWUP_MAX_DOCS` | 路徑待確認 | [agent/doc_followup/config.py#L45](../../agent/doc_followup/config.py#L45)（`load_doc_followup_config_from_env`，'5'） |
| `DOC_FOLLOWUP_MAX_TOTAL_CHARS` | 路徑待確認 | [agent/doc_followup/config.py#L44](../../agent/doc_followup/config.py#L44)（`load_doc_followup_config_from_env`，'26000'） |
| `DOC_FOLLOWUP_MAX_UUID_CANDIDATES` | 路徑待確認 | [agent/doc_followup/config.py#L50](../../agent/doc_followup/config.py#L50)（`load_doc_followup_config_from_env`，'3'） |
| `DOC_FOLLOWUP_PLANNER_TIMEOUT` | 路徑待確認 | [agent/doc_followup/config.py#L47](../../agent/doc_followup/config.py#L47)（`load_doc_followup_config_from_env`，'60'） |
| `DOC_FOLLOWUP_TIMEOUT` | 路徑待確認 | [agent/doc_followup/config.py#L48](../../agent/doc_followup/config.py#L48)（`load_doc_followup_config_from_env`，'180'） |
| `ENV` | 路徑待確認 | [shared/runtime_provenance.py#L98](../../shared/runtime_provenance.py#L98)（`index_config_paths`，未提供於此處）<br>[sra_api/security/signed_urls.py#L13](../../sra_api/security/signed_urls.py#L13)（`_secret`，未提供於此處）<br>[sra_api/services/auth_support.py#L116](../../sra_api/services/auth_support.py#L116)（`_is_production_env`，未提供於此處）<br>[sra_api/services/vercel_mock_runtime.py#L33](../../sra_api/services/vercel_mock_runtime.py#L33)（`is_production_like_environment`，未提供於此處） |
| `ES_PASSWORD` | 路徑待確認 | [agent/es/es_client.py#L101](../../agent/es/es_client.py#L101)（`_build_es`，未提供於此處）<br>[agent/es/mapping_health.py#L127](../../agent/es/mapping_health.py#L127)（`_build_probe_es`，未提供於此處）<br>[sra_api/services/sraf_deep_es_connection.py#L73](../../sra_api/services/sraf_deep_es_connection.py#L73)（`build_deep_es_connection`，未提供於此處） |
| `ES_TIMEOUT` | 使用中 | [agent/es/es_client.py#L87](../../agent/es/es_client.py#L87)（`es_request_timeout`，由程式計算或繼承） |
| `ES_URL` | 路徑待確認 | [agent/es/es_client.py#L93](../../agent/es/es_client.py#L93)（`_build_es`，未提供於此處）<br>[agent/es/mapping_health.py#L124](../../agent/es/mapping_health.py#L124)（`_build_probe_es`，未提供於此處）<br>[agent/es/mapping_health.py#L165](../../agent/es/mapping_health.py#L165)（`run_startup_es_mapping_check`，未提供於此處） |
| `ES_USERNAME` | 路徑待確認 | [agent/es/es_client.py#L100](../../agent/es/es_client.py#L100)（`_build_es`，未提供於此處）<br>[agent/es/mapping_health.py#L126](../../agent/es/mapping_health.py#L126)（`_build_probe_es`，未提供於此處）<br>[sra_api/services/sraf_deep_es_connection.py#L72](../../sra_api/services/sraf_deep_es_connection.py#L72)（`build_deep_es_connection`，未提供於此處） |
| `HANDOFF_IDENTITY_FILE` | 路徑待確認 | [run_sra_api.sh#L29](../../run_sra_api.sh#L29)（`啟動腳本`，程式字串（值不列出）） |
| `HANDOFF_LOG` | 路徑待確認 | [run_sra_api.sh#L20](../../run_sra_api.sh#L20)（`啟動腳本`，程式字串（值不列出）） |
| `HISTORY_MAX_CHARS` | 路徑待確認 | [sra_api/services/sessions.py#L115](../../sra_api/services/sessions.py#L115)（`模組載入`，'12000'） |
| `INDEXES_CONFIG` | 路徑待確認 | [shared/runtime_provenance.py#L91](../../shared/runtime_provenance.py#L91)（`index_config_paths`，未提供於此處） |
| `INDEXES_CONFIGS` | 路徑待確認 | [shared/runtime_provenance.py#L92](../../shared/runtime_provenance.py#L92)（`index_config_paths`，未提供於此處） |
| `INDEX_CONFIG` | 路徑待確認 | [shared/runtime_provenance.py#L91](../../shared/runtime_provenance.py#L91)（`index_config_paths`，未提供於此處） |
| `KILL_AUDIT_LOG` | 路徑待確認 | [run_sra_api.sh#L21](../../run_sra_api.sh#L21)（`啟動腳本`，程式字串（值不列出）） |
| `LAUNCHER_IDENTITY_FILE` | 路徑待確認 | [run_sra_api.sh#L23](../../run_sra_api.sh#L23)（`啟動腳本`，程式字串（值不列出））<br>[run_sra_api.sh#L141](../../run_sra_api.sh#L141)（`啟動腳本`，None） |
| `LOCK_FILE` | 路徑待確認 | [run_sra_api.sh#L22](../../run_sra_api.sh#L22)（`啟動腳本`，程式字串（值不列出）） |
| `MAX_EXPORTS_PER_SESSION` | 路徑待確認 | [sra_api/services/sessions.py#L109](../../sra_api/services/sessions.py#L109)（`模組載入`，'50'） |
| `MAX_SESSIONS` | 路徑待確認 | [sra_api/services/sessions.py#L74](../../sra_api/services/sessions.py#L74)（`模組載入`，'100'） |
| `MD_ALLOW_DETAILS` | 路徑待確認 | [sra_api/core/presenters/markdown_presenter.py#L69](../../sra_api/core/presenters/markdown_presenter.py#L69)（`build_markdown`，'1'） |
| `MODEL_BASE_URL` | 使用中 | [agent/data_agent/types.py#L20](../../agent/data_agent/types.py#L20)（`from_env`，程式字串（值不列出））<br>[agent/direct_llm_json.py#L50](../../agent/direct_llm_json.py#L50)（`__init__`，未提供於此處）<br>[agent/llm_utils/ollama_client.py#L100](../../agent/llm_utils/ollama_client.py#L100)（`__init__`，未提供於此處）<br>[agent/llm_utils/ollama_client_backup_0326.py#L27](../../agent/llm_utils/ollama_client_backup_0326.py#L27)（`__init__`，未提供於此處）<br>[agent/min_agent.py#L32](../../agent/min_agent.py#L32)（`模組載入`，程式字串（值不列出））<br>[sra_api/core/settings.py#L13](../../sra_api/core/settings.py#L13)（`模組載入`，程式字串（值不列出）） |
| `MODEL_ID` | 使用中 | [agent/agent.py#L435](../../agent/agent.py#L435)（`answer_with_routing`，程式字串（值不列出））<br>[agent/data_agent/types.py#L19](../../agent/data_agent/types.py#L19)（`from_env`，程式字串（值不列出））<br>[agent/direct_llm_json.py#L51](../../agent/direct_llm_json.py#L51)（`__init__`，未提供於此處）<br>[agent/llm_utils/ollama_client.py#L101](../../agent/llm_utils/ollama_client.py#L101)（`__init__`，程式字串（值不列出））<br>[agent/llm_utils/ollama_client_backup_0326.py#L28](../../agent/llm_utils/ollama_client_backup_0326.py#L28)（`__init__`，程式字串（值不列出））<br>[agent/min_agent.py#L31](../../agent/min_agent.py#L31)（`模組載入`，程式字串（值不列出））<br>[agent/refiners/query_refiner.py#L24](../../agent/refiners/query_refiner.py#L24)（`模組載入`，未提供於此處）<br>[agent/report_config.py#L10](../../agent/report_config.py#L10)（`_report_model`，未提供於此處）<br>[agent/routing.py#L17](../../agent/routing.py#L17)（`模組載入`，未提供於此處）<br>[agent/style_agent.py#L21](../../agent/style_agent.py#L21)（`模組載入`，未提供於此處）<br>[sra_api/core/proctitle.py#L23](../../sra_api/core/proctitle.py#L23)（`init_proctitle`，''）<br>[sra_api/core/settings.py#L14](../../sra_api/core/settings.py#L14)（`模組載入`，程式字串（值不列出）） |
| `MODEL_TEMPERATURE` | 路徑待確認 | [agent/data_agent/types.py#L21](../../agent/data_agent/types.py#L21)（`from_env`，'0'）<br>[agent/direct_llm_json.py#L52](../../agent/direct_llm_json.py#L52)（`__init__`，未提供於此處）<br>[agent/min_agent.py#L33](../../agent/min_agent.py#L33)（`模組載入`，'0'）<br>[sra_api/core/settings.py#L15](../../sra_api/core/settings.py#L15)（`模組載入`，'0'） |
| `NOW_REGION` | 路徑待確認 | [sra_api/services/auth_support.py#L81](../../sra_api/services/auth_support.py#L81)（`_is_vercel_environment`，未提供於此處）<br>[sra_api/services/editor_audit.py#L23](../../sra_api/services/editor_audit.py#L23)（`_is_vercel_environment`，未提供於此處）<br>[sra_api/services/vercel_mock_runtime.py#L13](../../sra_api/services/vercel_mock_runtime.py#L13)（`is_vercel_environment`，未提供於此處） |
| `OPENAI_API_KEY` | 路徑待確認 | [agent/min_agent.py#L39](../../agent/min_agent.py#L39)（`模組載入`，程式字串（值不列出）） |
| `OWNED_API_PID` | 路徑待確認 | [run_sra_api.sh#L383](../../run_sra_api.sh#L383)（`啟動腳本`，''） |
| `OWNED_API_START` | 路徑待確認 | [run_sra_api.sh#L383](../../run_sra_api.sh#L383)（`啟動腳本`，''） |
| `OWNED_HANDOFF_PID` | 路徑待確認 | [run_sra_api.sh#L437](../../run_sra_api.sh#L437)（`啟動腳本`，''） |
| `OWNED_LAUNCHER_START` | 路徑待確認 | [run_sra_api.sh#L150](../../run_sra_api.sh#L150)（`啟動腳本`，''） |
| `OWNED_SCHEDULE_PID` | 路徑待確認 | [run_sra_api.sh#L436](../../run_sra_api.sh#L436)（`啟動腳本`，''） |
| `PORT` | 使用中 | [config/deployment_bootstrap.py#L404](../../config/deployment_bootstrap.py#L404)（`main`，'9002'）<br>[run_sra_api.sh#L7](../../run_sra_api.sh#L7)（`啟動腳本`，'9002'） |
| `PORT_RELEASE_TIMEOUT_SECONDS` | 路徑待確認 | [run_sra_api.sh#L26](../../run_sra_api.sh#L26)（`啟動腳本`，'10'） |
| `PUBLIC_API_BASE` | 路徑待確認 | [sra_api/core/proctitle.py#L22](../../sra_api/core/proctitle.py#L22)（`init_proctitle`，''）<br>[sra_api/core/settings.py#L10](../../sra_api/core/settings.py#L10)（`模組載入`，未提供於此處）<br>[sra_api/security/sraf_handoff_config.py#L136](../../sra_api/security/sraf_handoff_config.py#L136)（`load_handoff_receiver_config`，未提供於此處）<br>[sra_api/services/sraf_deep_startup_config.py#L120](../../sra_api/services/sraf_deep_startup_config.py#L120)（`load_deep_startup_config`，未提供於此處） |
| `PY_ENV` | 路徑待確認 | [shared/runtime_provenance.py#L98](../../shared/runtime_provenance.py#L98)（`index_config_paths`，未提供於此處）<br>[sra_api/security/signed_urls.py#L13](../../sra_api/security/signed_urls.py#L13)（`_secret`，未提供於此處）<br>[sra_api/services/auth_support.py#L116](../../sra_api/services/auth_support.py#L116)（`_is_production_env`，未提供於此處）<br>[sra_api/services/vercel_mock_runtime.py#L33](../../sra_api/services/vercel_mock_runtime.py#L33)（`is_production_like_environment`，未提供於此處） |
| `REPORT_MODEL_ID` | 使用中 | [agent/report_config.py#L8](../../agent/report_config.py#L8)（`_report_model`，未提供於此處） |
| `REQUIREMENT_CONTROL_DB_CONNECTION` | 依模式啟用 | [config/deployment_bootstrap.py#L187](../../config/deployment_bootstrap.py#L187)（`_validate_site`，程式字串（值不列出））<br>[data_ingestion/requirements/connections.py#L217](../../data_ingestion/requirements/connections.py#L217)（`_load_private_source`，程式字串（值不列出））<br>[requirement_scheduler/cli.py#L39](../../requirement_scheduler/cli.py#L39)（`build_schedule_worker_from_env`，程式字串（值不列出））<br>[requirement_scheduler/cli.py#L59](../../requirement_scheduler/cli.py#L59)（`build_coordinator_from_env`，程式字串（值不列出））<br>[sra_api/main.py#L54](../../sra_api/main.py#L54)（`_initialize_requirements`，程式字串（值不列出）） |
| `REQUIREMENT_DB_SCHEMA` | 路徑待確認 | [requirement_scheduler/cli.py#L47](../../requirement_scheduler/cli.py#L47)（`build_schedule_worker_from_env`，程式字串（值不列出））<br>[requirement_scheduler/cli.py#L78](../../requirement_scheduler/cli.py#L78)（`build_coordinator_from_env`，程式字串（值不列出））<br>[sra_api/main.py#L55](../../sra_api/main.py#L55)（`_initialize_requirements`，程式字串（值不列出）） |
| `REQUIREMENT_E2E_ES_INDEX` | 路徑待確認 | [agent/external_capabilities.py#L117](../../agent/external_capabilities.py#L117)（`requirement_e2e_es_index`，未提供於此處） |
| `REQUIREMENT_E2E_EXTERNAL_MODE` | 路徑待確認 | [agent/external_capabilities.py#L629](../../agent/external_capabilities.py#L629)（`frozen_plan`，未提供於此處）<br>[sra_api/main.py#L149](../../sra_api/main.py#L149)（`lifespan`，未提供於此處） |
| `REQUIREMENT_HANDOFF_ALLOW_INSECURE_LOCALHOST` | 路徑待確認 | [requirement_scheduler/cli.py#L76](../../requirement_scheduler/cli.py#L76)（`build_coordinator_from_env`，'false'） |
| `REQUIREMENT_HANDOFF_API_BASE_URL` | 路徑待確認 | [requirement_scheduler/cli.py#L64](../../requirement_scheduler/cli.py#L64)（`build_coordinator_from_env`，無） |
| `REQUIREMENT_HANDOFF_BATCH_SIZE` | 路徑待確認 | [requirement_scheduler/cli.py#L75](../../requirement_scheduler/cli.py#L75)（`build_coordinator_from_env`，'20'） |
| `REQUIREMENT_HANDOFF_CONNECT_TIMEOUT` | 依模式啟用 | [requirement_scheduler/cli.py#L68](../../requirement_scheduler/cli.py#L68)（`build_coordinator_from_env`，'5'） |
| `REQUIREMENT_HANDOFF_CREDENTIAL_ENV` | 依模式啟用 | [requirement_scheduler/cli.py#L61](../../requirement_scheduler/cli.py#L61)（`build_coordinator_from_env`，程式字串（值不列出）） |
| `REQUIREMENT_HANDOFF_HEARTBEAT_INTERVAL` | 路徑待確認 | [requirement_scheduler/cli.py#L71](../../requirement_scheduler/cli.py#L71)（`build_coordinator_from_env`，'10'） |
| `REQUIREMENT_HANDOFF_LEASE_DURATION` | 路徑待確認 | [requirement_scheduler/cli.py#L72](../../requirement_scheduler/cli.py#L72)（`build_coordinator_from_env`，'45'） |
| `REQUIREMENT_HANDOFF_LOGICAL_PRINCIPAL` | 路徑待確認 | [agent/external_capabilities.py#L154](../../agent/external_capabilities.py#L154)（`verified_requirement_e2e_job_model`，未提供於此處）<br>[requirement_scheduler/cli.py#L65](../../requirement_scheduler/cli.py#L65)（`build_coordinator_from_env`，無）<br>[sra_api/services/requirement_report_word.py#L49](../../sra_api/services/requirement_report_word.py#L49)（`resolve_word`，由程式計算或繼承） |
| `REQUIREMENT_HANDOFF_MAX_BACKOFF` | 路徑待確認 | [requirement_scheduler/cli.py#L74](../../requirement_scheduler/cli.py#L74)（`build_coordinator_from_env`，'5'） |
| `REQUIREMENT_HANDOFF_OUTPUT_ROOT` | 路徑待確認 | [requirement_scheduler/cli.py#L67](../../requirement_scheduler/cli.py#L67)（`build_coordinator_from_env`，無）<br>[sra_api/services/requirement_e2e_runtime_evidence.py#L159](../../sra_api/services/requirement_e2e_runtime_evidence.py#L159)（`configured_runtime_evidence`，''）<br>[sra_api/services/requirement_e2e_runtime_evidence.py#L170](../../sra_api/services/requirement_e2e_runtime_evidence.py#L170)（`configured_published_artifact`，''） |
| `REQUIREMENT_HANDOFF_OWNER_ID` | 路徑待確認 | [requirement_scheduler/cli.py#L81](../../requirement_scheduler/cli.py#L81)（`build_coordinator_from_env`，未提供於此處） |
| `REQUIREMENT_HANDOFF_POLL_INTERVAL` | 依模式啟用 | [requirement_scheduler/cli.py#L70](../../requirement_scheduler/cli.py#L70)（`build_coordinator_from_env`，'2'） |
| `REQUIREMENT_HANDOFF_READ_TIMEOUT` | 依模式啟用 | [requirement_scheduler/cli.py#L69](../../requirement_scheduler/cli.py#L69)（`build_coordinator_from_env`，'60'） |
| `REQUIREMENT_HANDOFF_REQUEST_RETRIES` | 路徑待確認 | [requirement_scheduler/cli.py#L73](../../requirement_scheduler/cli.py#L73)（`build_coordinator_from_env`，'3'） |
| `REQUIREMENT_INVENTORY_ATTESTATIONS_FILE` | 路徑待確認 | [sra_api/services/requirement_inventory_provenance.py#L83](../../sra_api/services/requirement_inventory_provenance.py#L83)（`load_inventory_attestations`，未提供於此處） |
| `REQUIREMENT_PIPELINE_ENABLED` | 依模式啟用 | [sra_api/main.py#L153](../../sra_api/main.py#L153)（`lifespan`，未提供於此處） |
| `REQUIREMENT_SCHEDULER_ENABLED` | 依模式啟用 | [config/deployment_bootstrap.py#L415](../../config/deployment_bootstrap.py#L415)（`main`，未提供於此處）<br>[sra_api/main.py#L154](../../sra_api/main.py#L154)（`lifespan`，未提供於此處） |
| `REQUIREMENT_SCHEDULE_DB_SCHEMA` | 路徑待確認 | [requirement_scheduler/cli.py#L46](../../requirement_scheduler/cli.py#L46)（`build_schedule_worker_from_env`，程式字串（值不列出））<br>[requirement_scheduler/cli.py#L78](../../requirement_scheduler/cli.py#L78)（`build_coordinator_from_env`，程式字串（值不列出））<br>[sra_api/main.py#L56](../../sra_api/main.py#L56)（`_initialize_requirements`，程式字串（值不列出）） |
| `REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED` | 依模式啟用 | [requirement_scheduler/schedule_worker.py#L29](../../requirement_scheduler/schedule_worker.py#L29)（`parse_sql_refresh_enabled`，'false'） |
| `REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL` | 依模式啟用 | [requirement_scheduler/schedule_worker.py#L38](../../requirement_scheduler/schedule_worker.py#L38)（`parse_poll_interval`，'2.0'） |
| `REQUIREMENT_SOURCE_ALLOWED_ROOTS` | 路徑待確認 | [data_ingestion/requirements/source_adapters.py#L49](../../data_ingestion/requirements/source_adapters.py#L49)（`_confined_file`，''） |
| `REQUIREMENT_SOURCE_CONFIG_FILE` | 路徑待確認 | [data_ingestion/requirements/connections.py#L212](../../data_ingestion/requirements/connections.py#L212)（`_load_private_source`，''）<br>[requirement_scheduler/cli.py#L37](../../requirement_scheduler/cli.py#L37)（`build_schedule_worker_from_env`，''）<br>[sra_api/routers/requirement_schedules.py#L223](../../sra_api/routers/requirement_schedules.py#L223)（`_require_local_sql_refresh_configuration`，''） |
| `REQUIREMENT_SQL_REGISTRY_FILE` | 依模式啟用 | [shared/runtime_provenance.py#L114](../../shared/runtime_provenance.py#L114)（`requirement_sql_registry_path`，程式字串（值不列出）） |
| `SCHEDULE_IDENTITY_FILE` | 路徑待確認 | [run_sra_api.sh#L28](../../run_sra_api.sh#L28)（`啟動腳本`，程式字串（值不列出）） |
| `SCHEDULE_LOG` | 路徑待確認 | [run_sra_api.sh#L19](../../run_sra_api.sh#L19)（`啟動腳本`，程式字串（值不列出）） |
| `SECRET_KEY` | 路徑待確認 | [sra_api/services/auth_support.py#L122](../../sra_api/services/auth_support.py#L122)（`_token_secret`，未提供於此處） |
| `SESSION_MAX_CHARS` | 路徑待確認 | [agent/agent.py#L27](../../agent/agent.py#L27)（`模組載入`，'8000'） |
| `SESSION_STORE_ASSISTANT` | 路徑待確認 | [agent/agent.py#L28](../../agent/agent.py#L28)（`模組載入`，'1'） |
| `SESSION_STORE_DIR` | 路徑待確認 | [agent/agent.py#L25](../../agent/agent.py#L25)（`模組載入`，程式字串（值不列出）） |
| `SESSION_STORE_ENABLED` | 路徑待確認 | [agent/agent.py#L24](../../agent/agent.py#L24)（`模組載入`，'1'） |
| `SHUTDOWN_TIMEOUT_SECONDS` | 路徑待確認 | [run_sra_api.sh#L25](../../run_sra_api.sh#L25)（`啟動腳本`，'10'） |
| `SRAF_HANDOFF_CONFIG_FILE` | 路徑待確認 | [sra_api/security/sraf_handoff_config.py#L99](../../sra_api/security/sraf_handoff_config.py#L99)（`load_handoff_receiver_config`，未提供於此處） |
| `SRAF_HANDOFF_ENABLED` | 路徑待確認 | [sra_api/main.py#L212](../../sra_api/main.py#L212)（`lifespan`，'0'）<br>[sra_api/security/sraf_handoff_config.py#L93](../../sra_api/security/sraf_handoff_config.py#L93)（`load_handoff_receiver_config`，'0'）<br>[sra_api/security/sraf_handoff_lifecycle.py#L115](../../sra_api/security/sraf_handoff_lifecycle.py#L115)（`start_optional_handoff`，'0'） |
| `SRAF_HANDOFF_SUPERVISED_LAUNCH` | 路徑待確認 | [run_sra_api.sh#L11](../../run_sra_api.sh#L11)（`啟動腳本`，'0'） |
| `SRAF_OPENWEBUI_HANDOFF_CONFIG_FILE` | 路徑待確認 | [integrations/openwebui/sraf_backend_pipe.py#L73](../../integrations/openwebui/sraf_backend_pipe.py#L73)（`_pipe_config`，''） |
| `SRAF_REQUIREMENT_LAUNCHER_PID` | 路徑待確認 | [shared/requirement_runtime.py#L50](../../shared/requirement_runtime.py#L50)（`wait_for_dispatch`，無） |
| `SRAF_STRUCTURED_FIELD_EXPANSION` | 路徑待確認 | [agent/es/query_body.py#L303](../../agent/es/query_body.py#L303)（`build_main_query_body`，'off'） |
| `SRAF_TRUSTED_LAN_HTTP` | 使用中 | [sra_api/routers/editor.py#L168](../../sra_api/routers/editor.py#L168)（`editor_static_asset`，''）<br>[sra_api/routers/system_settings.py#L80](../../sra_api/routers/system_settings.py#L80)（`模組載入`，''） |
| `SRA_API_BASE` | 路徑待確認 | [batch_scheduler/config.py#L25](../../batch_scheduler/config.py#L25)（`from_env`，程式字串（值不列出）） |
| `SRA_AUTH_SECRET` | 路徑待確認 | [sra_api/services/auth_support.py#L122](../../sra_api/services/auth_support.py#L122)（`_token_secret`，未提供於此處） |
| `SRA_AUTH_TOKEN_TTL_SECONDS` | 路徑待確認 | [sra_api/services/auth_support.py#L135](../../sra_api/services/auth_support.py#L135)（`_token_ttl_seconds`，未提供於此處） |
| `SRA_AUTH_USERS_FILE` | 路徑待確認 | [sra_api/services/auth_support.py#L100](../../sra_api/services/auth_support.py#L100)（`_auth_file`，未提供於此處） |
| `SRA_BATCH_DB_PATH` | 路徑待確認 | [batch_scheduler/config.py#L25](../../batch_scheduler/config.py#L25)（`from_env`，程式字串（值不列出）） |
| `SRA_BATCH_HTTP_CONNECT_TIMEOUT` | 路徑待確認 | [batch_scheduler/config.py#L25](../../batch_scheduler/config.py#L25)（`from_env`，'10'） |
| `SRA_BATCH_HTTP_READ_TIMEOUT` | 路徑待確認 | [batch_scheduler/config.py#L25](../../batch_scheduler/config.py#L25)（`from_env`，'30'） |
| `SRA_BATCH_MAX_RETRIES` | 路徑待確認 | [batch_scheduler/config.py#L25](../../batch_scheduler/config.py#L25)（`from_env`，'3'） |
| `SRA_BATCH_OUTPUT_ROOT` | 路徑待確認 | [batch_scheduler/config.py#L25](../../batch_scheduler/config.py#L25)（`from_env`，程式字串（值不列出）） |
| `SRA_BATCH_POLL_SECONDS` | 路徑待確認 | [batch_scheduler/config.py#L25](../../batch_scheduler/config.py#L25)（`from_env`，'2'） |
| `SRA_BATCH_SERVICE_KEY` | 路徑待確認 | [batch_scheduler/config.py#L23](../../batch_scheduler/config.py#L23)（`from_env`，''） |
| `SRA_BOOTSTRAP_SUPERUSERS` | 路徑待確認 | [sra_api/services/auth_support.py#L193](../../sra_api/services/auth_support.py#L193)（`_load_bootstrap_superusers`，未提供於此處） |
| `SRA_BOOTSTRAP_SUPERUSERS_FILE` | 路徑待確認 | [sra_api/services/auth_support.py#L92](../../sra_api/services/auth_support.py#L92)（`_bootstrap_superusers_file`，未提供於此處） |
| `SRA_BOOTSTRAP_SUPERUSER_PASSWORD` | 路徑待確認 | [sra_api/services/auth_support.py#L201](../../sra_api/services/auth_support.py#L201)（`_load_bootstrap_superusers`，未提供於此處） |
| `SRA_BOOTSTRAP_SUPERUSER_USERNAME` | 路徑待確認 | [sra_api/services/auth_support.py#L200](../../sra_api/services/auth_support.py#L200)（`_load_bootstrap_superusers`，未提供於此處） |
| `SRA_DEPLOYMENT_STATE_DIR` | 路徑待確認 | [config/deployment_bootstrap.py#L88](../../config/deployment_bootstrap.py#L88)（`requirement_handoff_output_root`，由程式計算或繼承）<br>[config/deployment_bootstrap.py#L385](../../config/deployment_bootstrap.py#L385)（`bootstrap`，由程式計算或繼承） |
| `SRA_EDITOR_AUDIT_LOG` | 路徑待確認 | [sra_api/services/editor_audit.py#L34](../../sra_api/services/editor_audit.py#L34)（`audit_log_path`，未提供於此處） |
| `SRA_EDITOR_FORM_CONFIG` | 路徑待確認 | [shared/runtime_provenance.py#L134](../../shared/runtime_provenance.py#L134)（`editor_form_config_path`，未提供於此處） |
| `SRA_LOGIN_AUDIT_FILE` | 路徑待確認 | [sra_api/services/auth_support.py#L108](../../sra_api/services/auth_support.py#L108)（`_login_audit_file`，未提供於此處） |
| `SRA_REFERENCE_TEXT_FIELD` | 路徑待確認 | [agent/es/reference_text.py#L23](../../agent/es/reference_text.py#L23)（`get_reference_text_field`，未提供於此處） |
| `SRA_SERVICE_KEYS_FILE` | 路徑待確認 | [config/deployment_bootstrap.py#L280](../../config/deployment_bootstrap.py#L280)（`_bootstrap_locked`，由程式計算或繼承）<br>[sra_api/security/service_key_store.py#L31](../../sra_api/security/service_key_store.py#L31)（`__init__`，程式字串（值不列出）） |
| `SRA_SIGNED_URL_SECRET` | 路徑待確認 | [sra_api/security/signed_urls.py#L12](../../sra_api/security/signed_urls.py#L12)（`_secret`，''） |
| `SRA_SIGNED_URL_TTL_SECONDS` | 路徑待確認 | [sra_api/security/signed_urls.py#L32](../../sra_api/security/signed_urls.py#L32)（`sign_resource`，'86400'） |
| `SRA_VERCEL_MOCK_MODE` | 路徑待確認 | [sra_api/services/vercel_mock_runtime.py#L29](../../sra_api/services/vercel_mock_runtime.py#L29)（`mock_mode_requested`，未提供於此處） |
| `SRA_VERCEL_PREVIEW_LOGIN_SECRET` | 路徑待確認 | [sra_api/services/vercel_mock_runtime.py#L51](../../sra_api/services/vercel_mock_runtime.py#L51)（`preview_login_secret`，未提供於此處） |
| `TAKEOVER_COORDINATION_HELD` | 路徑待確認 | [run_sra_api.sh#L590](../../run_sra_api.sh#L590)（`啟動腳本`，'0'） |
| `TAKEOVER_LOCK_FILE` | 路徑待確認 | [run_sra_api.sh#L24](../../run_sra_api.sh#L24)（`啟動腳本`，程式字串（值不列出）） |
| `VERCEL` | 路徑待確認 | [sra_api/services/auth_support.py#L81](../../sra_api/services/auth_support.py#L81)（`_is_vercel_environment`，未提供於此處）<br>[sra_api/services/editor_audit.py#L23](../../sra_api/services/editor_audit.py#L23)（`_is_vercel_environment`，未提供於此處）<br>[sra_api/services/vercel_mock_runtime.py#L13](../../sra_api/services/vercel_mock_runtime.py#L13)（`is_vercel_environment`，未提供於此處） |
| `VERCEL_ENV` | 路徑待確認 | [sra_api/services/auth_support.py#L81](../../sra_api/services/auth_support.py#L81)（`_is_vercel_environment`，未提供於此處）<br>[sra_api/services/editor_audit.py#L23](../../sra_api/services/editor_audit.py#L23)（`_is_vercel_environment`，未提供於此處）<br>[sra_api/services/vercel_mock_runtime.py#L13](../../sra_api/services/vercel_mock_runtime.py#L13)（`is_vercel_environment`，未提供於此處）<br>[sra_api/services/vercel_mock_runtime.py#L34](../../sra_api/services/vercel_mock_runtime.py#L34)（`is_production_like_environment`，未提供於此處） |

## 開發及診斷設定（36）

| 參數 | 路徑狀態 | 讀取位置／該處預設 |
| --- | --- | --- |
| `DEBUG_CALL_LLM` | 路徑待確認 | [agent/llm_utils/ollama_client.py#L314](../../agent/llm_utils/ollama_client.py#L314)（`call_llm`，'0'）<br>[agent/llm_utils/ollama_client_backup_0326.py#L176](../../agent/llm_utils/ollama_client_backup_0326.py#L176)（`call_llm`，'1'） |
| `DEBUG_PROFILING` | 路徑待確認 | [agent/utils/profiler.py#L8](../../agent/utils/profiler.py#L8)（`模組載入`，'1'） |
| `ES_CLIENT_VERBOSE` | 路徑待確認 | [agent/es/es_client.py#L70](../../agent/es/es_client.py#L70)（`_filter_existing_indexes`，'0'）<br>[agent/es/es_client.py#L139](../../agent/es/es_client.py#L139)（`get_es`，'0'）<br>[agent/es/es_client.py#L227](../../agent/es/es_client.py#L227)（`init_index_cache`，'0'） |
| `ES_TOOLS_DEBUG` | 觀察與診斷 | [agent/tools_es/common.py#L113](../../agent/tools_es/common.py#L113)（`es_tools_debug_enabled`，'0'） |
| `SRAF_ARC_BILINGUAL` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_planner_hint.py#L380](../../agent/adaptive_retrieval/arc_deep_planner_hint.py#L380)（`candidate_expansion_scope_enabled`，未提供於此處）<br>[agent/es/arc_bilingual_shadow.py#L27](../../agent/es/arc_bilingual_shadow.py#L27)（`bilingual_shadow_enabled`，未提供於此處） |
| `SRAF_ARC_CAPTURE_ES_CA_FILE` | 路徑待確認 | [agent/es/evidence_core/arc_primary_capture.py#L83](../../agent/es/evidence_core/arc_primary_capture.py#L83)（`_connection_config`，無） |
| `SRAF_ARC_CAPTURE_ES_PASSWORD` | 路徑待確認 | [agent/es/evidence_core/arc_primary_capture.py#L82](../../agent/es/evidence_core/arc_primary_capture.py#L82)（`_connection_config`，無） |
| `SRAF_ARC_CAPTURE_ES_URL` | 路徑待確認 | [agent/es/evidence_core/arc_primary_capture.py#L71](../../agent/es/evidence_core/arc_primary_capture.py#L71)（`_connection_config`，無） |
| `SRAF_ARC_CAPTURE_ES_USERNAME` | 路徑待確認 | [agent/es/evidence_core/arc_primary_capture.py#L81](../../agent/es/evidence_core/arc_primary_capture.py#L81)（`_connection_config`，無） |
| `SRAF_ARC_DEEP_FREQUENCY` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_frequency_transport.py#L28](../../agent/adaptive_retrieval/arc_deep_frequency_transport.py#L28)（`deep_frequency_enabled`，未提供於此處） |
| `SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_frequency_transport.py#L53](../../agent/adaptive_retrieval/arc_deep_frequency_transport.py#L53)（`observe_same_pit_frequency`，未提供於此處）<br>[agent/arc_config_doctor.py#L74](../../agent/arc_config_doctor.py#L74)（`configuration_report`，未提供於此處） |
| `SRAF_ARC_DEEP_RESOURCE_METRICS` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_attempt_observer.py#L46](../../agent/adaptive_retrieval/arc_deep_attempt_observer.py#L46)（`run_journaled_attempt`，未提供於此處）<br>[agent/adaptive_retrieval/arc_deep_pair_batch.py#L86](../../agent/adaptive_retrieval/arc_deep_pair_batch.py#L86)（`run_journaled_batch`，未提供於此處）<br>[agent/adaptive_retrieval/arc_deep_planner_hint.py#L190](../../agent/adaptive_retrieval/arc_deep_planner_hint.py#L190)（`payload_for`，未提供於此處）<br>[agent/adaptive_retrieval/arc_deep_planner_hint.py#L623](../../agent/adaptive_retrieval/arc_deep_planner_hint.py#L623)（`history_switch_scope_enabled`，未提供於此處）<br>[agent/adaptive_retrieval/arc_deep_resource_metrics.py#L190](../../agent/adaptive_retrieval/arc_deep_resource_metrics.py#L190)（`execution_receipt`，未提供於此處）<br>[agent/adaptive_retrieval/arc_deep_resource_metrics.py#L236](../../agent/adaptive_retrieval/arc_deep_resource_metrics.py#L236)（`begin_measurement`，未提供於此處）<br>[sra_api/services/sraf_nround_claimed_job_runner.py#L498](../../sra_api/services/sraf_nround_claimed_job_runner.py#L498)（`execute_claimed_nround_job.generate`，未提供於此處）<br>[sra_api/services/sraf_nround_claimed_job_runner.py#L586](../../sra_api/services/sraf_nround_claimed_job_runner.py#L586)（`execute_claimed_nround_job.publish`，未提供於此處） |
| `SRAF_ARC_ES_FREQUENCY` | 路徑待確認 | [agent/es/arc_frequency_shadow.py#L29](../../agent/es/arc_frequency_shadow.py#L29)（`native_frequency_enabled`，未提供於此處） |
| `SRAF_ARC_ES_FREQUENCY_VERIFIED_INDEX` | 路徑待確認 | [agent/arc_config_doctor.py#L73](../../agent/arc_config_doctor.py#L73)（`configuration_report`，未提供於此處）<br>[agent/es/arc_frequency_shadow.py#L36](../../agent/es/arc_frequency_shadow.py#L36)（`_primary_scope_verified`，未提供於此處） |
| `SRAF_ARC_GROUP_FREQUENCY` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_local_advisory.py#L27](../../agent/adaptive_retrieval/arc_deep_local_advisory.py#L27)（`payload`，未提供於此處）<br>[agent/adaptive_retrieval/private_semantic_binding.py#L108](../../agent/adaptive_retrieval/private_semantic_binding.py#L108)（`semantic_rank_scope_enabled`，未提供於此處）<br>[agent/adaptive_retrieval/trusted_execution_loop.py#L242](../../agent/adaptive_retrieval/trusted_execution_loop.py#L242)（`run_trusted_nround`，未提供於此處）<br>[agent/data_agent/runtime.py#L280](../../agent/data_agent/runtime.py#L280)（`run_data_agent`，未提供於此處）<br>[agent/es/evidence_core/builder.py#L283](../../agent/es/evidence_core/builder.py#L283)（`build_hits_and_evidence`，未提供於此處） |
| `SRAF_ARC_LLM_PRIORITY` | 依模式啟用 | [agent/data_agent/runtime.py#L286](../../agent/data_agent/runtime.py#L286)（`run_data_agent`，未提供於此處）<br>[agent/es/arc_llm_priority.py#L27](../../agent/es/arc_llm_priority.py#L27)（`llm_priority_enabled`，未提供於此處） |
| `SRAF_ARC_MODE` | 路徑待確認 | [agent/arc_config_doctor.py#L27](../../agent/arc_config_doctor.py#L27)（`configuration_report`，未提供於此處）<br>[agent/arc_mode.py#L38](../../agent/arc_mode.py#L38)（`arc_shadow_enabled`，未提供於此處）<br>[agent/es/evidence_core/arc_a9_batch_runner.py#L67](../../agent/es/evidence_core/arc_a9_batch_runner.py#L67)（`run_private_batch`，未提供於此處）<br>[agent/es/evidence_core/arc_a9_frozen_report_pair.py#L51](../../agent/es/evidence_core/arc_a9_frozen_report_pair.py#L51)（`run_frozen_report_pair`，未提供於此處）<br>[agent/es/evidence_core/arc_a9_zero_strict_report_pair.py#L45](../../agent/es/evidence_core/arc_a9_zero_strict_report_pair.py#L45)（`run_zero_strict_report_pair`，未提供於此處）<br>[agent/es/evidence_core/arc_relax_replay.py#L427](../../agent/es/evidence_core/arc_relax_replay.py#L427)（`screen_relax_pipeline_acceptance`，未提供於此處） |
| `SRAF_ARC_ORDINARY_RESOURCE_METRICS` | 觀察與診斷 | [agent/arc_ordinary_resource_metrics.py#L118](../../agent/arc_ordinary_resource_metrics.py#L118)（`measure_ordinary_report.wrapped`，未提供於此處） |
| `SRAF_ARC_RANK` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_local_advisory.py#L47](../../agent/adaptive_retrieval/arc_deep_local_advisory.py#L47)（`payload`，未提供於此處）<br>[agent/adaptive_retrieval/private_semantic_binding.py#L107](../../agent/adaptive_retrieval/private_semantic_binding.py#L107)（`semantic_rank_scope_enabled`，未提供於此處）<br>[agent/es/evidence_core/builder.py#L291](../../agent/es/evidence_core/builder.py#L291)（`build_hits_and_evidence`，未提供於此處） |
| `SRAF_ARC_RANK_DEEP` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_rank_receipt.py#L29](../../agent/adaptive_retrieval/arc_deep_rank_receipt.py#L29)（`consume`，未提供於此處）<br>[agent/adaptive_retrieval/es_pit_adapter.py#L477](../../agent/adaptive_retrieval/es_pit_adapter.py#L477)（`search_fenced_es_round`，未提供於此處）<br>[agent/es/evidence_core/builder.py#L324](../../agent/es/evidence_core/builder.py#L324)（`build_hits_and_evidence`，未提供於此處） |
| `SRAF_ARC_RANK_NATIVE` | 路徑待確認 | [agent/es/evidence_core/builder.py#L314](../../agent/es/evidence_core/builder.py#L314)（`build_hits_and_evidence`，未提供於此處）<br>[agent/tools_es/search_news.py#L216](../../agent/tools_es/search_news.py#L216)（`forward`，未提供於此處） |
| `SRAF_ARC_RELAX` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_local_advisory.py#L118](../../agent/adaptive_retrieval/arc_deep_local_advisory.py#L118)（`payload`，未提供於此處）<br>[agent/adaptive_retrieval/coordinator.py#L445](../../agent/adaptive_retrieval/coordinator.py#L445)（`complete_round.check_a6_commit_window`，未提供於此處）<br>[agent/adaptive_retrieval/private_semantic_binding.py#L261](../../agent/adaptive_retrieval/private_semantic_binding.py#L261)（`prepare_private_semantic_grant.a6_scope_live`，未提供於此處）<br>[agent/adaptive_retrieval/trusted_execution_loop.py#L214](../../agent/adaptive_retrieval/trusted_execution_loop.py#L214)（`run_trusted_nround.a6_enabled`，未提供於此處）<br>[agent/adaptive_retrieval/trusted_execution_loop.py#L246](../../agent/adaptive_retrieval/trusted_execution_loop.py#L246)（`run_trusted_nround`，未提供於此處）<br>[agent/data_agent/runtime.py#L283](../../agent/data_agent/runtime.py#L283)（`run_data_agent`，未提供於此處）<br>[agent/es/arc_ordinary_a6_binding.py#L52](../../agent/es/arc_ordinary_a6_binding.py#L52)（`_compatible`，未提供於此處）<br>[agent/es/evidence_core/builder.py#L206](../../agent/es/evidence_core/builder.py#L206)（`build_hits_and_evidence`，未提供於此處）<br>[agent/tools_es/search_news.py#L227](../../agent/tools_es/search_news.py#L227)（`forward`，未提供於此處） |
| `SRAF_ARC_REVIEW` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_review.py#L35](../../agent/adaptive_retrieval/arc_deep_review.py#L35)（`deep_review_enabled`，未提供於此處）<br>[agent/es/arc_semantic_review_transport.py#L46](../../agent/es/arc_semantic_review_transport.py#L46)（`_approved_endpoint`，未提供於此處）<br>[agent/es/arc_semantic_review_transport.py#L196](../../agent/es/arc_semantic_review_transport.py#L196)（`observe_semantic_review`，未提供於此處） |
| `SRAF_ARC_REVIEW_CA_FILE` | 路徑待確認 | [agent/es/arc_semantic_review_transport.py#L69](../../agent/es/arc_semantic_review_transport.py#L69)（`_approved_endpoint`，未提供於此處） |
| `SRAF_ARC_REVIEW_DEEP` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_review.py#L34](../../agent/adaptive_retrieval/arc_deep_review.py#L34)（`deep_review_enabled`，未提供於此處） |
| `SRAF_ARC_REVIEW_EGRESS` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_review.py#L36](../../agent/adaptive_retrieval/arc_deep_review.py#L36)（`deep_review_enabled`，未提供於此處）<br>[agent/es/arc_semantic_review_transport.py#L47](../../agent/es/arc_semantic_review_transport.py#L47)（`_approved_endpoint`，未提供於此處） |
| `SRAF_ARC_REVIEW_ENDPOINT` | 路徑待確認 | [agent/es/arc_semantic_review_transport.py#L49](../../agent/es/arc_semantic_review_transport.py#L49)（`_approved_endpoint`，''） |
| `SRAF_ARC_REVIEW_MODEL` | 路徑待確認 | [agent/es/arc_semantic_review_transport.py#L50](../../agent/es/arc_semantic_review_transport.py#L50)（`_approved_endpoint`，''） |
| `SRAF_ARC_REVIEW_RESOURCE_METRICS` | 路徑待確認 | [agent/es/arc_semantic_review_transport.py#L231](../../agent/es/arc_semantic_review_transport.py#L231)（`observe_semantic_review`，未提供於此處） |
| `SRAF_ARC_REVIEW_SCOPE` | 路徑待確認 | [agent/data_agent/runtime.py#L285](../../agent/data_agent/runtime.py#L285)（`run_data_agent`，未提供於此處）<br>[agent/es/arc_review_scope.py#L35](../../agent/es/arc_review_scope.py#L35)（`review_scope_enabled`，未提供於此處） |
| `SRAF_ARC_REVIEW_VERIFIED_INDEX` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_review.py#L65](../../agent/adaptive_retrieval/arc_deep_review.py#L65)（`observe_deep_review`，未提供於此處）<br>[agent/arc_config_doctor.py#L75](../../agent/arc_config_doctor.py#L75)（`configuration_report`，''）<br>[agent/es/arc_review_scope.py#L38](../../agent/es/arc_review_scope.py#L38)（`review_scope_enabled`，未提供於此處）<br>[agent/es/arc_semantic_review_transport.py#L51](../../agent/es/arc_semantic_review_transport.py#L51)（`_approved_endpoint`，''） |
| `SRAF_ARC_STRATEGY` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_planner_hint.py#L24](../../agent/adaptive_retrieval/arc_deep_planner_hint.py#L24)（`hint_scope_enabled`，未提供於此處）<br>[agent/adaptive_retrieval/arc_deep_strategy_shadow.py#L88](../../agent/adaptive_retrieval/arc_deep_strategy_shadow.py#L88)（`observe_deep_strategy`，未提供於此處）<br>[agent/adaptive_retrieval/trusted_execution_loop.py#L245](../../agent/adaptive_retrieval/trusted_execution_loop.py#L245)（`run_trusted_nround`，未提供於此處）<br>[agent/data_agent/runtime.py#L284](../../agent/data_agent/runtime.py#L284)（`run_data_agent`，未提供於此處）<br>[agent/es/arc_ordinary_a6_binding.py#L53](../../agent/es/arc_ordinary_a6_binding.py#L53)（`_compatible`，未提供於此處）<br>[agent/es/arc_strategy_shadow.py#L31](../../agent/es/arc_strategy_shadow.py#L31)（`strategy_enabled`，未提供於此處）<br>[agent/es/evidence_core/builder.py#L207](../../agent/es/evidence_core/builder.py#L207)（`build_hits_and_evidence`，未提供於此處） |
| `SRAF_ARC_TIGHTEN` | 路徑待確認 | [agent/adaptive_retrieval/arc_deep_local_advisory.py#L130](../../agent/adaptive_retrieval/arc_deep_local_advisory.py#L130)（`payload`，未提供於此處）<br>[agent/adaptive_retrieval/trusted_execution_loop.py#L246](../../agent/adaptive_retrieval/trusted_execution_loop.py#L246)（`run_trusted_nround`，未提供於此處）<br>[agent/data_agent/runtime.py#L282](../../agent/data_agent/runtime.py#L282)（`run_data_agent`，未提供於此處）<br>[agent/es/evidence_core/builder.py#L314](../../agent/es/evidence_core/builder.py#L314)（`build_hits_and_evidence`，未提供於此處）<br>[agent/tools_es/search_news.py#L217](../../agent/tools_es/search_news.py#L217)（`forward`，未提供於此處）<br>[sra_api/services/sraf_nround_claimed_job_runner.py#L426](../../sra_api/services/sraf_nround_claimed_job_runner.py#L426)（`execute_claimed_nround_job.generate.tighten_enabled`，未提供於此處） |
| `SRAF_DEEP_CONTEXT_DISCOVERY` | 路徑待確認 | [sra_api/services/sraf_deep_startup_config.py#L122](../../sra_api/services/sraf_deep_startup_config.py#L122)（`load_deep_startup_config`，'0'） |
| `SRAF_DEEP_REPORT_SHARED_EVIDENCE` | 依模式啟用 | [config/report_evidence.py#L23](../../config/report_evidence.py#L23)（`shared_deep_report_evidence`，未提供於此處） |
| `SRAF_EVIDENCE_TRACE` | 觀察與診斷 | [agent/es/evidence_core/trace.py#L91](../../agent/es/evidence_core/trace.py#L91)（`from_env`，未提供於此處）<br>[agent/utils/report_evidence_trace.py#L50](../../agent/utils/report_evidence_trace.py#L50)（`emit_report_evidence_trace`，未提供於此處） |

## 舊版相容設定（2）

| 參數 | 路徑狀態 | 讀取位置／該處預設 |
| --- | --- | --- |
| `QUERY_REFINER_TIMEOUT` | 相容回退 | [agent/config/query_refiner_settings.py#L40](../../agent/config/query_refiner_settings.py#L40)（`load_report_refiner_config`，'60'）<br>[agent/refiners/query_refiner.py#L27](../../agent/refiners/query_refiner.py#L27)（`模組載入`，'60'） |
| `REPORT_TIMEOUT` | 相容回退 | [agent/report_config.py#L30](../../agent/report_config.py#L30)（`_report_timeout`，未提供於此處） |

## 已核對的動態鍵（8）

[agent/es/evidence_core/group_frequency.py#L43](../../agent/es/evidence_core/group_frequency.py#L43) 按欄位名稱讀取，僅適用啟用的 ARC 本機觀察；配置值受各欄位的程式上限約束。

`SRAF_ARC_GROUP_FREQUENCY_MAX_CHARS`、`SRAF_ARC_GROUP_FREQUENCY_MAX_GROUPS`、`SRAF_ARC_GROUP_FREQUENCY_MAX_HITS`、`SRAF_ARC_GROUP_FREQUENCY_MAX_ROWS`、`SRAF_ARC_GROUP_FREQUENCY_MAX_ROWS_PER_HIT`、`SRAF_ARC_GROUP_FREQUENCY_MAX_ROW_CHARS`、`SRAF_ARC_GROUP_FREQUENCY_MAX_TERMS`、`SRAF_ARC_GROUP_FREQUENCY_MAX_TERM_CHARS`

## 範例中未確認讀取路徑（9）

以下名稱仍須核對外部工具、啟動流程或動態鍵。

`REQUIREMENT_CONTROL_DB_DATABASE`、`REQUIREMENT_CONTROL_DB_DRIVER`、`REQUIREMENT_CONTROL_DB_PASSWORD`、`REQUIREMENT_CONTROL_DB_SERVER`、`REQUIREMENT_CONTROL_DB_TRUSTED_CONNECTION`、`REQUIREMENT_CONTROL_DB_USER`、`SRA_SMOKE_OPENWEBUI_KEY`、`SRA_SMOKE_READONLY_KEY`、`SRA_SMOKE_REPORT_KEY`
