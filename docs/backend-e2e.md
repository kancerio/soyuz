# Backend HTTP E2E tests

The E2E suite starts the actual NestJS application and connects to disposable
PostgreSQL, Redis, and AI-service mock containers. It verifies these user-visible
HTTP flows:

- registration and login return working JWTs;
- protected profile and chat routes reject requests without a JWT;
- a registered user can create a private chat with another registered user;
- a chat member can send a message and another member can retrieve it;
- translation and assist requests travel from Backend to the AI service and back
  in mock mode;
- invalid registration data and duplicate email addresses are rejected;
- a user outside a private chat cannot read it.

The suite does not test browser workflows, WebSocket delivery, or real AI model
quality/provider uptime. The AI calls explicitly use mock mode; this verifies
the service boundary and request/response contract, not a real model.

## Safety and setup

Set `E2E_TESTS=true` to enable the suite. The test file refuses to start unless
`DB_DATABASE` ends with `_test`. It applies the project's TypeORM migrations and
does not drop the schema. The provided Docker Compose file uses an ephemeral
database and Redis containers, so running `down` removes the test data.

From the repository root in PowerShell:

```powershell
docker compose -f docker-compose.e2e.yml up -d --wait
Set-Location backend
$env:E2E_TESTS = 'true'
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '5433'
$env:DB_USERNAME = 'messenger'
$env:DB_PASSWORD = 'e2e-secret'
$env:DB_DATABASE = 'soyuz_e2e_test'
$env:DB_MIGRATIONS_RUN = 'true'
$env:REDIS_HOST = '127.0.0.1'
$env:REDIS_PORT = '6380'
$env:AI_SERVICE_URL = 'http://127.0.0.1:8001'
$env:JWT_SECRET = 'test-only-e2e-secret'
npm.cmd ci
npm.cmd run test:e2e -- --runInBand
Set-Location ..
docker compose -f docker-compose.e2e.yml down
```

The provided services bind to host ports 5433 and 6380, avoiding the normal
development ports. If a test run is interrupted, stop them with:

```powershell
docker compose -f docker-compose.e2e.yml down
```

CI runs the same suite against PostgreSQL 15 and Redis 7 services. To run just
the E2E suite in CI or locally after setting the variables above:

```sh
cd backend
npm run test:e2e -- --runInBand
```
