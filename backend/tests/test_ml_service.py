import uuid

import pytest
from fastapi import HTTPException

from app.core.config import get_settings
from app.ml_service import _authorize


def test_ml_service_rejects_tenant_header_mismatch():
    tenant_id = uuid.uuid4()
    token = get_settings().ml_service_token.get_secret_value()
    with pytest.raises(HTTPException) as error:
        _authorize(token, str(uuid.uuid4()), tenant_id)
    assert error.value.status_code == 403


def test_ml_service_rejects_missing_service_key():
    with pytest.raises(HTTPException) as error:
        _authorize(None, str(uuid.uuid4()), uuid.uuid4())
    assert error.value.status_code == 401
