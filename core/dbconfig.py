def database_config(env) -> dict:
    """Cloud SQL via the Cloud Run connector socket when CLOUD_SQL_CONNECTION_NAME is set,
    otherwise a DATABASE_URL (docker compose, CI, local)."""
    connection = env("CLOUD_SQL_CONNECTION_NAME", default="")
    if connection:
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME", default="loopdesk"),
            "USER": env("DB_USER", default="loopdesk"),
            "PASSWORD": env("DB_PASSWORD"),
            "HOST": f"/cloudsql/{connection}",
            "PORT": "",
        }
    return env.db("DATABASE_URL", default="postgres://loopdesk:loopdesk@localhost:5432/loopdesk")
