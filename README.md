# tibia-data-pipeline

Job semanal que lee TibiaWiki con [tibiawiki-sql](https://github.com/Galarzaa90/tibiawiki-sql), arma un dataset de **NPCs** (con coordenadas, ofertas, destinos y Rashid) e **imbuements** (con sus materiales), y lo publica en Turso como una versión nueva. El backend `tibia-merchants-api` solo lee esa versión; la app nunca habla con Turso.

## Qué hace cada ejecución

1. **Generar**: `tibiawikisql==9.0.0 generate --skip-images --skip-deprecated`, solo con las categorías `npcs`, `items` e `imbuements`, en un SQLite temporal.
2. **Transformar**: convierte ese SQLite a nuestro modelo (`src/tibia_pipeline/extract.py`). Si tibiawiki-sql renombra una columna, falla aquí con un mensaje claro.
3. **Validar** (`validate.py`), antes de tocar Turso:
   - aborta si hay menos de `MIN_NPCS`, si cae más de `MAX_DROP_RATIO` el número de NPCs o imbuements frente al dataset activo, si menos de `MIN_COORDINATE_RATIO` de los NPCs tiene coordenadas, si faltan posiciones de Rashid o hay ids duplicados;
   - corrige y avisa: coordenadas fuera del mapa (se guardan sin posición), ofertas o materiales que apuntan a ítems inexistentes (se descartan).
4. **URLs de imagen**: no se descarga ningún binario. Pide a la API de MediaWiki la URL real (`static.wikia.nocookie.net`) de `File:<título>.gif` (NPCs e ítems) y `File:<título>.png` (imbuements), en lotes de 50. Solo vuelve a pedir las de artículos nuevos o editados, y todas cada `IMAGE_FULL_REFRESH_DAYS`.
5. **Cargar y activar**: inserta todo con un `dataset_id` nuevo (`AAAAMMDDhhmmss` UTC) en estado `staging`, cuenta las filas en Turso y, si cuadran, cambia `active_dataset` con **una sola sentencia**. Si algo falla, borra la carga y la versión anterior sigue activa.
6. **Limpiar**: conserva la activa y la anterior (`KEEP_DATASETS=2`) para poder volver atrás.

Ejecución en seco contra TibiaWiki (18 dic 2026): 1231 NPC (34 de evento), 99.8 % con coordenadas y ninguna fuera del mapa, 72 imbuements con 1 a 3 materiales, 2553 ítems referenciados y 13 527 ofertas. La generación tardó 97 s; resolver las 3856 URLs de imagen desde cero, 67 s (14 archivos no existen en la wiki y quedan en `NULL`).

Códigos de salida: `0` publicado, `1` fallo (red, Turso, esquema, otra carga en curso), `2` validación fallida (no se publicó nada), `3` configuración inválida.

## Crear la base en Turso

```bash
turso auth login
turso db locations                                   # elige la región más cercana a tu backend
turso group create tibia --location <código>
turso db create tibia-data --group tibia
turso db show tibia-data --url                       # -> TURSO_DATABASE_URL
turso db tokens create tibia-data                    # -> TURSO_WRITE_TOKEN (solo para este job)
turso db tokens create tibia-data --read-only        # -> para el backend
```

Las tablas las crea el propio job en su primera ejecución.

## Ejecución semanal en GitHub Actions (actual)

`.github/workflows/weekly.yml` corre el job los miércoles a las 12:00 UTC y también a mano desde **Actions → Publicar dataset semanal → Run workflow** (con la opción `dry_run` para solo validar). Usa `concurrency`, así que nunca corren dos publicaciones a la vez. Si falla, GitHub te avisa por correo y el dataset anterior sigue activo.

Configura dos secrets en **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Valor |
| --- | --- |
| `TURSO_DATABASE_URL` | La salida de `turso db show tibia-data --url` |
| `TURSO_WRITE_TOKEN` | La salida de `turso db tokens create tibia-data` |

El workflow de CI (`ci.yml`) es otra cosa: corre los tests y construye la imagen en cada PR, sin token y sin tocar Turso.

## Alternativa: desplegar en Dokploy

Usa una sola de las dos opciones para publicar: si activas Dokploy, desactiva el workflow semanal.

1. Crea un servicio **Compose** apuntando a este repo (usa `docker-compose.yml`).
2. En sus variables de entorno pon `TURSO_DATABASE_URL` y `TURSO_WRITE_TOKEN` (ver `.env.example` para los opcionales).
3. Despliega: el contenedor queda en espera (`idle`).
4. En **Schedules** crea un job de tipo Compose sobre el servicio `pipeline`, comando `python -m tibia_pipeline run` y el cron que prefieras, por ejemplo `0 12 * * 3` (miércoles 12:00).

Dokploy ejecuta los schedules con `docker exec`, por eso el contenedor tiene que estar corriendo. Alternativa sin Dokploy: un cron del host con `docker compose run --rm pipeline run`.

## Ejecutar en local

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest

# Genera y valida sin escribir en Turso (tarda: lee toda la wiki de NPCs, ítems e imbuements)
python -m tibia_pipeline run --dry-run
# Reutiliza un SQLite ya generado
python -m tibia_pipeline run --db ./tibiawiki.db
```

## Esquema (para el backend)

Todas las tablas de datos llevan `dataset_id`. El backend lee siempre el de `active_dataset`.

### Modelo entidad-relación

Las relaciones son lógicas: se garantizan en el pipeline (validación + conteo de filas), no con `FOREIGN KEY` declaradas. Toda relación entre tablas de datos incluye también el `dataset_id`.

```mermaid
erDiagram
    dataset ||--o| active_dataset : "es la activa"
    dataset ||--o{ npc : contiene
    dataset ||--o{ item : contiene
    dataset ||--o{ imbuement : contiene
    dataset ||--|{ rashid_position : contiene
    npc ||--o{ npc_offer : "compra/vende"
    item ||--o{ npc_offer : "item ofrecido"
    item ||--o{ npc_offer : "moneda (currency_item_id)"
    npc ||--o{ npc_destination : "viaja a"
    imbuement ||--|{ imbuement_material : requiere
    item ||--o{ imbuement_material : "es material"

    dataset {
        INTEGER id PK "AAAAMMDDhhmmss UTC"
        TEXT status "staging | active | retired"
        TEXT source "tibiawiki-sql 9.0.0"
        TEXT source_generated_at
        TEXT created_at
        TEXT activated_at
        INTEGER npc_count
        INTEGER imbuement_count
    }
    active_dataset {
        INTEGER k PK "siempre 1"
        INTEGER dataset_id FK
    }
    npc {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT job
        TEXT race
        TEXT gender
        TEXT city
        TEXT location
        TEXT subarea
        INTEGER x "NULL si no tiene"
        INTEGER y
        INTEGER z
        TEXT version
        TEXT status "active | event"
        TEXT image_url
        TEXT wiki_url
        TEXT wiki_edited_at
    }
    item {
        INTEGER dataset_id PK,FK
        INTEGER id PK
        TEXT title
        TEXT name
        TEXT image_url
        TEXT wiki_url
    }
    npc_offer {
        INTEGER dataset_id FK
        INTEGER npc_id FK
        INTEGER item_id FK
        TEXT kind "buy | sell"
        INTEGER price
        INTEGER currency_item_id FK
    }
    npc_destination {
        INTEGER dataset_id FK
        INTEGER npc_id FK
        TEXT name
        INTEGER price
        TEXT notes
    }
    rashid_position {
        INTEGER dataset_id PK,FK
        INTEGER day PK "0 lunes .. 6 domingo"
        TEXT city
        TEXT location
        INTEGER x
        INTEGER y
        INTEGER z
    }
    imbuement {
        INTEGER dataset_id PK,FK
        INTEGER id PK
        TEXT title
        TEXT name
        TEXT tier "Basic | Intricate | Powerful"
        TEXT type
        TEXT category
        TEXT effect
        TEXT slots
        TEXT version
        TEXT image_url
        TEXT wiki_url
        TEXT wiki_edited_at
    }
    imbuement_material {
        INTEGER dataset_id PK,FK
        INTEGER imbuement_id PK,FK
        INTEGER item_id PK,FK
        INTEGER amount
    }
    image_cache {
        TEXT file_name PK
        TEXT url
        TEXT article_edited_at
        TEXT resolved_at
    }
```

| Tabla | Contenido |
| --- | --- |
| `dataset` | Versión, estado (`staging`/`active`/`retired`), origen, conteos |
| `active_dataset` | Una fila: el `dataset_id` vigente. Úsalo como `ETag` |
| `npc` | id (article_id de la wiki), nombre, job, raza, ciudad, `x/y/z` absolutos o `NULL`, `image_url`, `wiki_url` |
| `item` | Solo los ítems que aparecen en ofertas o materiales, con `image_url` |
| `npc_offer` | `kind = 'sell'` el NPC vende, `'buy'` el NPC compra; `price` en `currency_item_id` (casi siempre Gold Coin) |
| `npc_destination` | Viajes del NPC, precio y notas |
| `rashid_position` | `day` 0 = lunes … 6 = domingo, ciudad, ubicación y `x/y/z` |
| `imbuement` | Nombre, tier, tipo, categoría, efecto, slots, `image_url` |
| `imbuement_material` | Ítem y cantidad que pide cada imbuement |
| `image_cache` | Interna del job, el backend no la necesita |

Consultas de ejemplo:

```sql
-- Versión vigente (ETag)
SELECT dataset_id FROM active_dataset;

-- Catálogo de NPCs para el mapa
SELECT id, name, job, city, x, y, z, image_url FROM npc WHERE dataset_id = :ds ORDER BY name;

-- Qué vende un NPC
SELECT i.name, i.image_url, o.price, c.name AS currency
FROM npc_offer o
JOIN item i ON i.dataset_id = o.dataset_id AND i.id = o.item_id
JOIN item c ON c.dataset_id = o.dataset_id AND c.id = o.currency_item_id
WHERE o.dataset_id = :ds AND o.npc_id = :npc AND o.kind = 'sell';

-- Imbuements con lo que necesita cada uno
SELECT im.name, im.tier, im.effect, im.slots, im.image_url,
       it.name AS material, m.amount, it.image_url AS material_image
FROM imbuement im
JOIN imbuement_material m ON m.dataset_id = im.dataset_id AND m.imbuement_id = im.id
JOIN item it ON it.dataset_id = m.dataset_id AND it.id = m.item_id
WHERE im.dataset_id = :ds
ORDER BY im.type, im.tier, it.name;

-- Rashid hoy (el backend calcula el día con el server save de Tibia)
SELECT city, location, x, y, z FROM rashid_position WHERE dataset_id = :ds AND day = :day;
```

## Licencia de los datos

El contenido de TibiaWiki es [CC BY-SA 3.0](https://community.fandom.com/wiki/Help:Licensing): la API y la app tienen que citar TibiaWiki con un enlace. `wiki_url` va en cada fila para eso.
