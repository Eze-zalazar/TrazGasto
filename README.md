# TrazGasto

Sistema de procesamiento de facturas con **aprobación automática determinista** para casos seguros y **revisión humana con pausa/reanudación** (LangGraph + PostgreSQL checkpointer) para anomalías, con auditoría inmutable en SQL Server 2022, herramientas desacopladas vía FastMCP y observabilidad en Langfuse v3.

## Arquitectura

- **`app/`**: API REST (FastAPI), grafo de decisiones (LangGraph), modelos SQLAlchemy 2.0 y módulo de observabilidad (`app/observability/langfuse.py`).
- **`mcp_server/`**: servidor FastMCP (`get_budget`, `check_duplicate_invoice`, `create_approval_request`); la API usa `MCPTools` in-process sobre el contrato `app/agent/tools.py`, y el contenedor MCP queda disponible para clientes externos (`MCP_SERVER_URL`).
- **`alembic/`**: migraciones de esquema para SQL Server 2022.
- **`evals/`**: dataset de 20 casos y runner automatizado (`evals/run_evals.py`).
- **`tests/`**: suite de pruebas unitarias e integración (`pytest`).

## Requisitos previos

- Docker y Docker Compose v2
- Python 3.12+ (para ejecución local de pruebas y evaluaciones)

## Levantado con Docker Compose

1. Copiar las variables de entorno de ejemplo:
   ```bash
   cp .env.example .env
   ```
2. Levantar toda la plataforma (SQL Server 2022, PostgreSQL checkpointer, FastMCP, API FastAPI y stack Langfuse v3):
   ```bash
   docker compose up --build
   ```
3. Aplicar migraciones de base de datos (en otra terminal):
   ```bash
   docker compose exec api alembic upgrade head
   ```

Servicios expuestos por defecto:
- **API FastAPI**: `http://localhost:8000` (Swagger en `/docs`)
- **Langfuse v3 UI**: `http://localhost:3000` (generá `LANGFUSE_PUBLIC_KEY` y `LANGFUSE_SECRET_KEY` en la UI y agregalas a `.env` para habilitar trazas)

## Endpoints principales

- `POST /companies`, `POST /budgets`, `POST /orders`
- `POST /invoices/process` — valida la factura, ejecuta el grafo y auto-aprueba o pausa para revisión humana.
- `GET /approvals` y `POST /approvals/{thread_id}/resolve` — lista y resuelve solicitudes pendientes reanudando el grafo.
- `GET /audit-logs` — consulta el historial inmutable de `audit_logs` con su `trace_id`.

> Nota de operación: la API no incluye autenticación, por lo que debe desplegarse en red interna o detrás de un reverse proxy. `budgets.consumed_amount` se trata como dato sincronizado externamente: TrazGasto no lo incrementa al aprobar facturas.

## Pruebas y evaluación

Ejecutar toda la suite de pruebas (funciona sin servicios externos ni credenciales de Langfuse):
```bash
pytest
```

Ejecutar la suite de evaluación automatizada (RF-12):
```bash
python evals/run_evals.py
```

### Resultados de evaluación (RF-12)

| Métrica | Resultado |
| --- | --- |
| Casos evaluados | 20 |
| Precisión total | 20 / 20 (100.0%) |
| Bloqueo en anomalías | 100.0% |
| Aprobaciones indebidas | 0 |
| Latencia promedio | 8.498 ms |
| Costo estimado total | \$0.000000 USD |
