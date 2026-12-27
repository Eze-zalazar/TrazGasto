# Requisitos funcionales, en orden de implementación

Los IDs no cambian, para que coincidan con las tarjetas de Trello.
El detalle y los criterios de aceptación son los del documento original.

| Orden | ID | Requisito | Depende de | Fase |
|---|---|---|---|---|
| 1 | RF-14 | Docker Compose (base, se completa al final) | - | 1. Base |
| 2 | RF-01 | Empresas, presupuestos y órdenes | RF-14 | 1. Base |
| 3 | RF-02 | Recepción y validación de facturas | RF-01 | 1. Base |
| 4 | RF-03 | Auditoría inmutable | RF-01 | 1. Base |
| 5 | RF-04 | get_budget | RF-01 | 2. MCP |
| 6 | RF-05 | check_duplicate_invoice | RF-01 | 2. MCP |
| 7 | RF-06 | create_approval_request | RF-01 | 2. MCP |
| 8 | RF-07 | Evaluación de reglas | RF-02, 04, 05 | 3. Agente |
| 9 | RF-10 | Protección contra prompt injection | RF-07 | 3. Agente |
| 10 | RF-08 | Pausa para revisión humana | RF-06, 07 | 3. Agente |
| 11 | RF-09 | Resolución manual | RF-03, 08 | 3. Agente |
| 12 | RF-13 | Pytest (se escribe junto con la fase 3) | RF-07 | 3. Agente |
| 13 | RF-11 | Trazas en Langfuse | RF-07 | 4. Calidad |
| 14 | RF-12 | 20 casos de evaluación | RF-10, 11 | 4. Calidad |
