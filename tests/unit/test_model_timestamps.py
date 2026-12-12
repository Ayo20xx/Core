from app.models.auth_session import RefreshToken, UserSession
from app.models.user import User


def test_timestamp_columns_have_database_defaults():
    timestamp_columns = (
        (User, ("created_at", "updated_at")),
        (UserSession, ("created_at", "last_used_at")),
        (RefreshToken, ("created_at",)),
    )

    for model, column_names in timestamp_columns:
        for column_name in column_names:
            assert model.__table__.c[column_name].server_default is not None

    assert "updated_at" not in UserSession.__table__.c
    assert "updated_at" not in RefreshToken.__table__.c
