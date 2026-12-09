from django.db import migrations

CREATE = """
CREATE FUNCTION audit_activitylog_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_activitylog is append-only (% not allowed)', TG_OP
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_activitylog_no_update_delete
    BEFORE UPDATE OR DELETE ON audit_activitylog
    FOR EACH ROW EXECUTE FUNCTION audit_activitylog_append_only();
"""

DROP = """
DROP TRIGGER IF EXISTS audit_activitylog_no_update_delete ON audit_activitylog;
DROP FUNCTION IF EXISTS audit_activitylog_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("audit", "0001_initial")]

    operations = [migrations.RunSQL(sql=CREATE, reverse_sql=DROP)]
