-- Photo search by look-alike (Roboflow / SigLIP) stores one small "fingerprint" per product picture.
-- The app tries to run this itself when it starts. If your database says "permission denied", run it once by hand:
--   Neon: open the SQL Editor on your project and run the two statements below.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS product_embeddings (
    product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    model VARCHAR(12) NOT NULL,
    image_url TEXT NOT NULL,
    embedding vector,
    error_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (product_id, model));
