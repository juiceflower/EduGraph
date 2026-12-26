IDENTITY_DDL = (
    "CREATE CONSTRAINT entity_identity IF NOT EXISTS FOR (n:Entity) REQUIRE n.entity_id IS UNIQUE",
    "CREATE CONSTRAINT score_identity IF NOT EXISTS FOR (n:ScoreRecord) REQUIRE n.record_id IS UNIQUE",
    "CREATE CONSTRAINT document_identity IF NOT EXISTS FOR (n:RagDocument) REQUIRE n.document_id IS UNIQUE",
    "CREATE CONSTRAINT import_identity IF NOT EXISTS FOR (n:ImportRun) REQUIRE n.run_id IS UNIQUE",
)

QUERY_DDL = (
    "CREATE INDEX university_name IF NOT EXISTS FOR (n:University) ON (n.name)",
    "CREATE INDEX entity_type_name IF NOT EXISTS FOR (n:Entity) ON (n.type, n.normalized_name)",
    "CREATE INDEX university_province_name IF NOT EXISTS FOR (n:University) ON (n.province_id, n.normalized_name)",
    "CREATE INDEX offering_university IF NOT EXISTS FOR (n:MajorOffering) ON (n.university_id)",
    "CREATE INDEX score_conditions IF NOT EXISTS FOR (n:ScoreRecord) ON (n.university_id, n.province_id, n.year, n.category)",
    "CREATE INDEX rag_document_entity IF NOT EXISTS FOR (n:RagDocument) ON (n.entity_id)",
)
