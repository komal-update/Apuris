async def test_openapi_documents_error_envelope(client):
    schema = (await client.get("/openapi.json")).json()
    assert "ErrorResponse" in schema["components"]["schemas"]
    assert schema["paths"]["/readyz"]["get"]["responses"]["503"]
