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

## Decisiones de diseño y supuestos

- **Aprobación determinista:** las reglas financieras (duplicados por número, proveedor, monto y fecha, presupuesto disponible, umbral de auto-aprobación y detección de *prompt injection*) se evalúan por código con `Decimal`, nunca por un LLM. Esto garantiza 0% de aprobaciones indebidas, costo $0 y latencia de ~9 ms.
- **`budgets.consumed_amount` sincronizado externamente:** TrazGasto consulta el saldo disponible (`total_amount - consumed_amount`) para decidir, pero no modifica el acumulado al aprobar una factura; se asume que el libro mayor / ERP externo es la fuente de verdad del consumo.
- **API sin autenticación integrada:** pensada para ejecutarse en red interna detrás de un API Gateway / reverse proxy que resuelva autenticación y autorización, evitando reinventar ese mecanismo dentro del servicio.
- **`MCPTools` in-process en la API:** el servidor FastMCP se expone en el contenedor `mcp_server` para clientes externos, mientras la API reutiliza el mismo contrato `Tools` in-process para evitar saltos de red innecesarios y compartir una única transacción atómica con SQL Server (estado de la factura, solicitud de aprobación y `audit_logs`).

## Visuales

### Flujo del grafo de decisión

```mermaid
flowchart TD
    START([START]) --> consult["consult"]
    consult --> check_rules{"check_rules"}
    check_rules -->|"Sin anomalías"| APPROVED["APPROVED"]
    APPROVED --> FIN([END])
    check_rules -->|"DUPLICATE / OVER_BUDGET / OVER_AUTO_LIMIT / PROMPT_INJECTION"| request_approval["request_approval"]
    request_approval --> human_review["human_review (interrupt)"]
    human_review --> resolve["POST /approvals/{thread_id}/resolve"]
    resolve -->|"approved: true"| APPROVED_HUMAN["APPROVED"]
    resolve -->|"approved: false"| REJECTED["REJECTED"]
    APPROVED_HUMAN --> FIN
    REJECTED --> FIN
```

### Trazabilidad en Langfuse
![Traza de ejecución en Langfuse](docs/images/langfuse-trace.png)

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
