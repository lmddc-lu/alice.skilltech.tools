# How to install and run Alice

This guide walks through installing Alice on a single host with Docker Compose. You will start the main stack (frontend, API, sync worker, database, object storage, queue), provision object storage, then start the RAG pipeline that handles document parsing and inference.

Alice is built around the principle of only using open-source components and running everything ourselves. For that reason, we did not develop a managed cloud deployment, the project is intended to be self-hosted.

## Overview

Alice is made of three Docker Compose stacks:

- **Main stack**: `docker-compose.yml` at the repo root. Runs the frontend, API, sync worker, PostgreSQL, Redis, RabbitMQ, and a bundled Garage instance for S3-compatible storage.
- **RAG pipeline**: `services/docker-compose-full.yml`, or `docker-compose-full-gpu.yml` if you have a GPU. Runs Haystack, Docling Serve, Qdrant, and the PII filter.
- **Page fetcher**: `services/firecrawl/docker-compose.yml`. Runs [Firecrawl](https://github.com/firecrawl/firecrawl), which fetches the web pages added as sources.

It is recommended to run the RAG pipeline on a machine with a GPU to accelerate document parsing. In this guide, the main stack and the RAG pipeline run on the same machine, but they can be separated as long as the main stack can reach the pipeline's ports (`HAYSTACK_URL`, `HAYSTACK_INFERENCE_URL`, `HAYSTACK_INGESTION_URL`). The page fetcher runs on its own server.

## Requirements

- Docker and Docker Compose.
- An OIDC provider for educator login.
- An S3-compatible object store. The main stack uses [Garage](https://garagehq.deuxfleurs.fr/) by default; you can also point Alice at your own S3.
- An OpenAI-compatible endpoint for LLM and embedding inference.

## 1. Configure the main stack

1. Clone the repository.
2. Copy the environment template: `cp .env.example .env`.
3. Edit `.env`. At minimum, fill in the **OAuth / OIDC** section with the credentials from your OIDC provider.
4. If you are using the bundled Garage, follow the [Garage quick-start](https://garagehq.deuxfleurs.fr/documentation/quick-start/) to create a `.garage_conf/garage.toml` file. If you are bringing your own S3, remove the Garage service from `docker-compose.yml`.
5. Fill in the **Firecrawl** section (`FIRECRAWL_URL`, `FIRECRAWL_API_KEY`) with the page fetcher set up in the next step. The sync worker does not start without them.

## Set up the page fetcher

Run the page fetcher on its own server with its own public IP, so the page requests it makes on behalf of teachers do not come from the Alice servers. Its Firecrawl API has no authentication of its own; the bundled Caddy proxy only lets the Alice servers' IPs through, with the shared token.

1. On that server, copy the `services/firecrawl` folder of the repository and create its environment: `cp .env.example .env`.
2. Edit `.env`: set `FIRECRAWL_DOMAIN` to the server's public hostname (Caddy gets a TLS certificate for it), `FIRECRAWL_API_KEY` to a long random token, `FIRECRAWL_ALLOWED_IPS` to the public IPs of the Alice hosts running the sync worker, and `FIRECRAWL_POSTGRES_PASSWORD`.
3. Start it: `docker compose up -d`.
4. Check it from an Alice host:

   ```bash
   curl -X POST https://<FIRECRAWL_DOMAIN>/v2/scrape \
     -H "Authorization: Bearer <FIRECRAWL_API_KEY>" \
     -H "Content-Type: application/json" \
     -d '{"url": "https://example.com", "formats": ["markdown"]}'
   ```

   The answer is a JSON document with `"success": true` and the page's markdown.

In the main stack's `.env`, set `FIRECRAWL_URL=https://<FIRECRAWL_DOMAIN>` and the same `FIRECRAWL_API_KEY`.

## 2. Start the main stack

```bash
docker compose --profile dev up --build -d
```

At this point the API will run, but it cannot store uploads yet because Garage has no bucket and no access keys. Provision them in the next step.

## 3. Provision Garage object storage

Open the Garage web UI at [localhost:3909](http://localhost:3909) and:

1. Go to **Cluster**, click your node, then click **Assign**.
2. Set **Zone** to `garage` and **Capacity** to whatever you want to allocate to S3. Confirm and click **Apply**.
3. In the **Bucket** tab, create a bucket whose name matches the `MINIO_BUCKET_NAME` value in your `.env`.
4. In the **Keys** tab, create a new key (the name does not matter).
5. Back in **Buckets**, open your bucket, click **Manage > Permissions > Allow Key**, and grant read, write, and owner to your key.
6. Return to **Keys**, copy the **Key ID** and **Secret key**, and paste them into `MINIO_ACCESS_KEY` and `MINIO_SECRET_KEY` in your `.env`.

## 4. Restart the main stack

Apply the new S3 credentials:

```bash
docker compose --profile dev down
docker compose --profile dev up --build -d
```

The API health check will still fail with:

```
WARNING:app.api_v2.routes.utils:Hayhooks health check failed: All connection attempts failed
```

This is expected, the RAG pipeline is not running yet.

## 5. Start the RAG pipeline

```bash
cd services
cp .env.example .env
```

Edit `services/.env` and set `LLM_API_BASE`, `LLM_API_KEY`, `EMBED_API_BASE`, and `EMBED_API_KEY` to a valid OpenAI-compatible endpoint.

Then start the pipeline. Without a GPU:

```bash
docker compose -f docker-compose-full.yml up --build -d
```

With a GPU:

```bash
docker compose -f docker-compose-full-gpu.yml up --build -d
```

Once it is up, the main stack's Hayhooks health check should pass.

## Optional: decode formulas to LaTeX

By default Docling detects mathematical formulas but does not decode them - they appear as `<!-- formula-not-decoded -->` placeholders in the parsed text. Enabling formula enrichment runs Docling's CodeFormula model to convert each formula into LaTeX. This adds an extra model pass per formula, so leave it off unless your documents are formula-heavy.

The model itself is already baked into the `docling` image (see `services/docling/Dockerfile`), so enabling it is a config change:

1. Set `DOCLING_DO_FORMULA_ENRICHMENT=true` in `services/.env`.
2. Recreate the services that read the flag so it takes effect:

   ```bash
   docker compose -f docker-compose-full-gpu.yml up -d --force-recreate docling hayhooks-ingestion
   ```

Documents ingested before enabling this keep their placeholders; re-ingest them to get the decoded LaTeX.

## 6. Verify the installation

Open [localhost:4200](http://localhost:4200). Log in via OIDC, create a chatbot, upload a small document, and start a conversation with it. If the chatbot answers with a citation back to your document, everything is wired up correctly.
