import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["MEDIA_STORAGE_PATH"] = "./phase2_test_media"
os.environ["JWT_SECRET"] = "test-only-signing-secret"

import app.models  # noqa: F401,E402
from app.db import Base, engine  # noqa: E402

Base.metadata.create_all(bind=engine)
