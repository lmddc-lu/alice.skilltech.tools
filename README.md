# Alice

Alice is a tool to create educational chatbots grounded in knowledge bases
assembled from course materials: uploaded documents (PDF, Office documents,
H5P, SCORM and cmi5 packages, images, plain text), web pages, and content
synced from Moodle.

## How it works

**Educators** log in via OIDC, create a chatbot, and pick a persona. Files,
web pages and Moodle connections live in a personal library, so the same
content can be linked to several chatbots. They then share the chatbot via
a URL or a QR code (public, password-protected, or SSO-only).

**Learners** scan the QR code to chat on their phone, or open the URL on a
laptop or tablet. Each answer is grounded in the knowledge base and returned
with citations to the source documents.

![Educator dashboard listing chatbots](docs/images/my-chatbots.png)
*Educators manage all their chatbots from a single dashboard.*

![Chatbot creation wizard on the persona step](docs/images/chatbot-creation-wizard.png)
*A short wizard creates the chatbot: name, persona, opening question and prompt suggestions.*

![Library listing web pages linked to several chatbots](docs/images/library.png)
*Files, web pages and Moodle connections are added once to the library and linked to any chatbot.*

![Learner chat interface with cited answers](docs/images/chat-interface.png)
*Learners chat with the bot and get answers grounded in the course materials, with citations.*

![Chat interface on a phone](docs/images/mobile-chat.png)
*The chat also works on phones: learners scan the chatbot's QR code, or open the same link on a laptop or tablet.*

![Supervised session dashboard with four rooms, one of them flagged](docs/images/session-dashboard.png)
*In a [supervised session](docs/guides/supervised-sessions.md), each student or group gets a room and the teacher follows every conversation live.*

## Features

- [Custom personas](docs/guides/custom-persona.md) on top of the Assistant, Teacher and Study Companion presets
- [Moodle synchronisation](docs/guides/moodle-sync.md) of course content
- [Web pages as sources](docs/guides/url-sources.md), fetched again on every synchronisation
- [Supervised sessions](docs/guides/supervised-sessions.md) giving teachers live oversight of a chatbot used in class
- [PII filter](docs/guides/pii-filter.md) that checks messages for personal data before they reach the LLM
- [OpenAI-compatible API](docs/guides/api-access.md) to query a chatbot from your own application
- [Export and import](docs/guides/chatbot-export.md) of a chatbot as a zip archive

## Stack

- Docker Compose for development and production
- Angular frontend
- FastAPI for the Python API
    - Alembic for database migrations
    - SQLModel for the Python ORM
    - UV for Python package management
- PostgreSQL as the SQL database
- Garage for S3 storage (currently included in Docker Compose)
- Qdrant as the vector store
- Valkey for ingestion job tracking and RAG session storage
- RabbitMQ for message queueing
    - FastStream for the Python client integrated with FastAPI
    - Pika for the Python client
- Haystack for RAG pipeline management
    - Docling Serve for file parsing
- Firecrawl for fetching web pages
- Presidio with GLiNER for the PII filter
- An OpenAI compatible endpoint for LLM/Embeddings inference

## Documentation

Documentation is available [here](https://documentation.skilltech.tools/platform/alice.skilltech.tools/) or locally in the [docs/](docs/index.md) folder. To run Alice yourself, see the [installation guide](docs/guides/installation.md).

## License

This project is licensed under the GNU AFFERO GENERAL PUBLIC LICENSE Version 3, 19 November 2007, you may obtain the source code on [Github](https://github.com/lmddc-lu/alice.skilltech.tools/). Please check the CREDITS.md file at the root of the repository for more details about the licences and contributors.

---

Created by [LMDDC](https://lmddc.lu).
