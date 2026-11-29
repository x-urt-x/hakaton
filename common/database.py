"""PostgreSQL connection shared by independent applications."""
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / 'database' / '.env'


def connect(config=DEFAULT_CONFIG):
    """Return a connection; the caller owns its lifetime."""
    import psycopg

    settings = {}
    for number, line in enumerate(Path(config).read_text(encoding='utf-8-sig').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep or not key.strip():
            raise ValueError(f'Invalid config line {number}: expected KEY=value')
        settings[key.strip()] = value.strip()
    return psycopg.connect(
        host=settings['DB_HOST'], port=int(settings['DB_PORT']),
        dbname=settings['POSTGRES_DB'], user=settings['POSTGRES_USER'],
        password=settings['POSTGRES_PASSWORD'], autocommit=True,
    )
