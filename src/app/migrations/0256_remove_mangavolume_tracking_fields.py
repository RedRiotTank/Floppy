# Generated cleanup: volume cards only track physical ownership, not reading.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('app', '0255_mangavolume_end_date_mangavolume_notes_and_more'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    'ALTER TABLE "app_mangavolume" DROP COLUMN "end_date";',
                    reverse_sql=migrations.RunSQL.noop,
                ),
                migrations.RunSQL(
                    'ALTER TABLE "app_mangavolume" DROP COLUMN "notes";',
                    reverse_sql=migrations.RunSQL.noop,
                ),
                migrations.RunSQL(
                    'ALTER TABLE "app_mangavolume" DROP COLUMN "score";',
                    reverse_sql=migrations.RunSQL.noop,
                ),
                migrations.RunSQL(
                    'ALTER TABLE "app_mangavolume" DROP COLUMN "start_date";',
                    reverse_sql=migrations.RunSQL.noop,
                ),
                migrations.RunSQL(
                    'ALTER TABLE "app_mangavolume" DROP COLUMN "status";',
                    reverse_sql=migrations.RunSQL.noop,
                ),
            ],
            state_operations=[
                migrations.RemoveField(
                    model_name='mangavolume',
                    name='end_date',
                ),
                migrations.RemoveField(
                    model_name='mangavolume',
                    name='notes',
                ),
                migrations.RemoveField(
                    model_name='mangavolume',
                    name='score',
                ),
                migrations.RemoveField(
                    model_name='mangavolume',
                    name='start_date',
                ),
                migrations.RemoveField(
                    model_name='mangavolume',
                    name='status',
                ),
            ],
        ),
    ]
