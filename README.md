# tibia-data-pipeline

Job semanal que lee TibiaWiki con [tibiawiki-sql](https://github.com/Galarzaa90/tibiawiki-sql), arma un dataset con **todas sus categorías** (NPCs con coordenadas, ofertas, destinos y Rashid; imbuements con materiales; ítems con atributos; criaturas con loot, habilidades y resistencias; hechizos; misiones; casas con posición; outfits; mounts; achievements; charms; libros; mundos y updates) y lo publica en Turso como una versión nueva. El backend `tibia-merchants-api` solo lee esa versión; la app nunca habla con Turso.

## Qué hace cada ejecución

1. **Generar**: `tibiawikisql==9.0.0 generate --skip-images --skip-deprecated` con todas las categorías, en un SQLite temporal.
2. **Transformar**: convierte ese SQLite a nuestro modelo (`src/tibia_pipeline/extract.py`). Si tibiawiki-sql renombra una columna, falla aquí con un mensaje claro.
3. **Validar** (`validate.py`), antes de tocar Turso:
   - aborta si hay menos de `MIN_NPCS`, si cae más de `MAX_DROP_RATIO` el número de NPCs o imbuements frente al dataset activo, si menos de `MIN_COORDINATE_RATIO` de los NPCs tiene coordenadas, si faltan posiciones de Rashid o hay ids duplicados;
   - aborta también si cualquier tabla con 20 filas o más cae más de `MAX_DROP_RATIO` frente al dataset activo;
   - corrige y avisa: coordenadas fuera del mapa (se guardan sin posición), filas que apuntan a ítems, criaturas, misiones u outfits inexistentes (se descartan).
4. **URLs de imagen**: no se descarga ningún binario. Pide a la API de MediaWiki la URL real (`static.wikia.nocookie.net`) de `File:<título>.gif` (NPCs, ítems, criaturas, hechizos, mounts) y `File:<título>.png` (imbuements, charms), en lotes de 50. Solo vuelve a pedir las de artículos nuevos o editados, y todas cada `IMAGE_FULL_REFRESH_DAYS`.
5. **Cargar y activar**: inserta todo con un `dataset_id` nuevo (`AAAAMMDDhhmmss` UTC) en estado `staging`, cuenta las filas en Turso y, si cuadran, cambia `active_dataset` con **una sola sentencia**. Si algo falla, borra la carga y la versión anterior sigue activa.
6. **Limpiar**: conserva la activa y la anterior (`KEEP_DATASETS=2`) para poder volver atrás.

Ejecución en seco contra TibiaWiki (18 dic 2026), todas las categorías: 1231 NPC (99.8 % con coordenadas), 72 imbuements, 9628 ítems con 21 604 atributos, 2115 criaturas con 19 455 entradas de loot, 195 hechizos, 369 misiones, 995 casas, 136 outfits, 254 mounts, 585 achievements, 1226 libros, 292 mundos y 701 updates; unas 95 000 filas en total. La generación tarda unos 3 minutos. La primera vez hay que resolver unas 13 500 URLs de imagen (unos 4 minutos); después solo las de artículos editados.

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

Las relaciones son lógicas: se garantizan en el pipeline (validación + conteo de filas), no con `FOREIGN KEY` declaradas. Toda relación entre tablas de datos incluye también el `dataset_id`. El diagrama se genera con `python -m tibia_pipeline er` (un test comprueba que este README está al día).

Mapa de relaciones (solo claves):

```mermaid
erDiagram
    dataset ||--o| active_dataset : "es la activa"
    npc ||--o{ npc_offer : "compra/vende"
    item ||--o{ npc_offer : "item ofrecido"
    item ||--o{ npc_offer : "moneda (currency_item_id)"
    npc ||--o{ npc_destination : "viaja a"
    imbuement ||--|{ imbuement_material : requiere
    item ||--o{ imbuement_material : "es material"

    dataset {
        INTEGER id PK "AAAAMMDDhhmmss UTC"
    }
    active_dataset {
        INTEGER k PK "siempre 1"
        INTEGER dataset_id FK
    }
    npc {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    npc_offer {
        INTEGER dataset_id FK
        INTEGER npc_id FK
        INTEGER item_id FK
        INTEGER currency_item_id FK
    }
    npc_destination {
        INTEGER dataset_id FK
        INTEGER npc_id FK
    }
    rashid_position {
        INTEGER dataset_id PK,FK
        INTEGER day PK "0 lunes .. 6 domingo"
    }
    imbuement {
        INTEGER dataset_id PK,FK
        INTEGER id PK
    }
    imbuement_material {
        INTEGER dataset_id PK,FK
        INTEGER imbuement_id PK,FK
        INTEGER item_id PK,FK
    }
    image_cache {
        TEXT file_name PK
    }

    item ||--o{ item_attribute : "item_id"
    item ||--o{ item_sound : "item_id"
    item ||--o{ item_store_offer : "item_id"
    item ||--o{ item_proficiency_perk : "item_id"
    item ||--o{ item_key : "item_id"
    creature ||--o{ creature_ability : "creature_id"
    creature ||--o{ creature_max_damage : "creature_id"
    creature ||--o{ creature_sound : "creature_id"
    creature ||--o{ creature_drop : "creature_id"
    item ||--o{ creature_drop : "item_id"
    quest ||--o{ quest_danger : "quest_id"
    creature ||--o{ quest_danger : "creature_id"
    quest ||--o{ quest_reward : "quest_id"
    item ||--o{ quest_reward : "item_id"
    outfit ||--o{ outfit_quest : "outfit_id"
    quest ||--o{ outfit_quest : "quest_id"
    item ||--o{ book : "item_id"

    item {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    item_attribute {
        INTEGER dataset_id FK
        INTEGER item_id FK
    }
    item_sound {
        INTEGER dataset_id FK
        INTEGER item_id FK
    }
    item_store_offer {
        INTEGER dataset_id FK
        INTEGER item_id FK
    }
    item_proficiency_perk {
        INTEGER dataset_id FK
        INTEGER item_id FK
    }
    item_key {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        INTEGER item_id FK
    }
    creature {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    creature_ability {
        INTEGER dataset_id FK
        INTEGER creature_id FK
    }
    creature_max_damage {
        INTEGER dataset_id FK
        INTEGER creature_id FK
    }
    creature_sound {
        INTEGER dataset_id FK
        INTEGER creature_id FK
    }
    creature_drop {
        INTEGER dataset_id FK
        INTEGER creature_id FK
        INTEGER item_id FK
    }
    spell {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    quest {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    quest_danger {
        INTEGER dataset_id FK
        INTEGER quest_id FK
        INTEGER creature_id FK
    }
    quest_reward {
        INTEGER dataset_id FK
        INTEGER quest_id FK
        INTEGER item_id FK
    }
    house {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    outfit {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    outfit_quest {
        INTEGER dataset_id FK
        INTEGER outfit_id FK
        INTEGER quest_id FK
    }
    mount {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    achievement {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    charm {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    book {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        INTEGER item_id FK
    }
    world {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
    game_update {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
    }
```

<details><summary>Diagrama completo con todas las columnas</summary>

```mermaid
erDiagram
    dataset ||--o| active_dataset : "es la activa"
    dataset ||--o{ npc : contiene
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

    dataset ||--o{ item : contiene
    item ||--o{ item_attribute : "item_id"
    item ||--o{ item_sound : "item_id"
    item ||--o{ item_store_offer : "item_id"
    item ||--o{ item_proficiency_perk : "item_id"
    dataset ||--o{ item_key : contiene
    item ||--o{ item_key : "item_id"
    dataset ||--o{ creature : contiene
    creature ||--o{ creature_ability : "creature_id"
    creature ||--o{ creature_max_damage : "creature_id"
    creature ||--o{ creature_sound : "creature_id"
    creature ||--o{ creature_drop : "creature_id"
    item ||--o{ creature_drop : "item_id"
    dataset ||--o{ spell : contiene
    dataset ||--o{ quest : contiene
    quest ||--o{ quest_danger : "quest_id"
    creature ||--o{ quest_danger : "creature_id"
    quest ||--o{ quest_reward : "quest_id"
    item ||--o{ quest_reward : "item_id"
    dataset ||--o{ house : contiene
    dataset ||--o{ outfit : contiene
    outfit ||--o{ outfit_quest : "outfit_id"
    quest ||--o{ outfit_quest : "quest_id"
    dataset ||--o{ mount : contiene
    dataset ||--o{ achievement : contiene
    dataset ||--o{ charm : contiene
    dataset ||--o{ book : contiene
    item ||--o{ book : "item_id"
    dataset ||--o{ world : contiene
    dataset ||--o{ game_update : contiene

    item {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT actual_name
        TEXT plural
        TEXT article
        INTEGER is_marketable
        INTEGER is_stackable
        INTEGER is_pickupable
        INTEGER is_immobile
        INTEGER value_sell
        INTEGER value_buy
        REAL weight
        TEXT item_class
        TEXT item_type
        TEXT type_secondary
        TEXT flavor_text
        INTEGER light_color
        INTEGER light_radius
        TEXT version
        INTEGER client_id
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
        TEXT image_url
    }
    item_attribute {
        INTEGER dataset_id FK
        INTEGER item_id FK
        TEXT name
        TEXT value
    }
    item_sound {
        INTEGER dataset_id FK
        INTEGER item_id FK
        TEXT content
    }
    item_store_offer {
        INTEGER dataset_id FK
        INTEGER item_id FK
        INTEGER price
        INTEGER amount
        TEXT currency
    }
    item_proficiency_perk {
        INTEGER dataset_id FK
        INTEGER item_id FK
        INTEGER proficiency_level
        TEXT skill_image
        TEXT icon
        TEXT effect
    }
    item_key {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        INTEGER number
        INTEGER item_id FK
        TEXT name
        TEXT material
        TEXT location
        TEXT origin
        TEXT notes
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
    }
    creature {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT plural
        TEXT library_race
        TEXT article
        INTEGER hitpoints
        INTEGER experience
        INTEGER armor
        REAL mitigation
        INTEGER speed
        TEXT creature_class
        TEXT type_primary
        TEXT type_secondary
        TEXT bestiary_class
        TEXT bestiary_level
        TEXT bestiary_occurrence
        TEXT bosstiary_class
        INTEGER runs_at
        INTEGER summon_cost
        INTEGER convince_cost
        INTEGER illusionable
        INTEGER pushable
        INTEGER push_objects
        INTEGER paralysable
        INTEGER sees_invisible
        TEXT spawn_type
        INTEGER is_boss
        REAL cooldown
        INTEGER modifier_physical
        INTEGER modifier_earth
        INTEGER modifier_fire
        INTEGER modifier_ice
        INTEGER modifier_energy
        INTEGER modifier_death
        INTEGER modifier_holy
        INTEGER modifier_drown
        INTEGER modifier_lifedrain
        INTEGER modifier_healing
        TEXT walks_through
        TEXT walks_around
        TEXT location
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
        TEXT image_url
    }
    creature_ability {
        INTEGER dataset_id FK
        INTEGER creature_id FK
        TEXT name
        TEXT effect
        TEXT element
    }
    creature_max_damage {
        INTEGER dataset_id FK
        INTEGER creature_id FK
        INTEGER physical
        INTEGER earth
        INTEGER fire
        INTEGER ice
        INTEGER energy
        INTEGER death
        INTEGER holy
        INTEGER drown
        INTEGER lifedrain
        INTEGER manadrain
        INTEGER summons
        INTEGER total
    }
    creature_sound {
        INTEGER dataset_id FK
        INTEGER creature_id FK
        TEXT content
    }
    creature_drop {
        INTEGER dataset_id FK
        INTEGER creature_id FK
        INTEGER item_id FK
        REAL chance
        INTEGER min
        INTEGER max
    }
    spell {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT words
        TEXT effect
        TEXT spell_type
        TEXT group_spell
        TEXT group_secondary
        TEXT group_rune
        TEXT element
        INTEGER base_power
        INTEGER level
        INTEGER mana
        INTEGER soul
        INTEGER is_premium
        INTEGER is_promotion
        INTEGER is_wheel_spell
        INTEGER is_passive
        INTEGER cooldown
        INTEGER cooldown2
        INTEGER cooldown3
        INTEGER cooldown_group
        INTEGER cooldown_group_secondary
        INTEGER knight
        INTEGER sorcerer
        INTEGER druid
        INTEGER paladin
        INTEGER monk
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
        TEXT image_url
    }
    quest {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT location
        INTEGER is_rookgaard_quest
        TEXT type
        INTEGER quest_log
        TEXT legend
        INTEGER level_required
        INTEGER level_recommended
        TEXT active_time
        TEXT estimated_time
        INTEGER is_premium
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
    }
    quest_danger {
        INTEGER dataset_id FK
        INTEGER quest_id FK
        INTEGER creature_id FK
    }
    quest_reward {
        INTEGER dataset_id FK
        INTEGER quest_id FK
        INTEGER item_id FK
    }
    house {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        INTEGER house_id
        TEXT title
        TEXT name
        TEXT city
        TEXT street
        TEXT location
        INTEGER beds
        INTEGER rent
        INTEGER size
        INTEGER rooms
        INTEGER floors
        INTEGER x
        INTEGER y
        INTEGER z
        INTEGER is_guildhall
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
    }
    outfit {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT outfit_type
        INTEGER is_premium
        INTEGER is_bought
        INTEGER is_tournament
        INTEGER full_price
        TEXT achievement
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
    }
    outfit_quest {
        INTEGER dataset_id FK
        INTEGER outfit_id FK
        INTEGER quest_id FK
        TEXT unlock_type
    }
    mount {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        INTEGER speed
        TEXT taming_method
        INTEGER is_buyable
        INTEGER price
        TEXT achievement
        INTEGER light_color
        INTEGER light_radius
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
        TEXT image_url
    }
    achievement {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        INTEGER grade
        INTEGER points
        TEXT description
        TEXT spoiler
        INTEGER is_secret
        INTEGER is_premium
        INTEGER achievement_id
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
    }
    charm {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT type
        TEXT effect
        INTEGER cost_level_1
        INTEGER cost_level_2
        INTEGER cost_level_3
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
        TEXT image_url
    }
    book {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT book_type
        INTEGER item_id FK
        TEXT location
        TEXT blurb
        TEXT author
        TEXT prev_book
        TEXT next_book
        TEXT text
        TEXT version
        TEXT status
        TEXT wiki_edited_at
        TEXT wiki_url
    }
    world {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT location
        TEXT pvp_type
        INTEGER is_preview
        INTEGER is_experimental
        TEXT online_since
        TEXT offline_since
        TEXT merged_into
        INTEGER battleye
        TEXT battleye_type
        TEXT protected_since
        INTEGER world_board
        INTEGER trade_board
        TEXT wiki_edited_at
        TEXT wiki_url
    }
    game_update {
        INTEGER dataset_id PK,FK
        INTEGER id PK "article_id de TibiaWiki"
        TEXT title
        TEXT name
        TEXT release_date
        INTEGER news_id
        TEXT type_primary
        TEXT type_secondary
        TEXT previous
        TEXT next
        TEXT version
        TEXT summary
        TEXT changes
        TEXT wiki_edited_at
        TEXT wiki_url
    }
```

</details>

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

## Cambios de esquema (migraciones)

`schema_migration` guarda qué versiones del esquema ya se aplicaron, y `DatasetRepository.ensure_schema` aplica las que falten al empezar cada ejecución. Cada migración es idempotente y **nunca borra tablas ni columnas**, así que los datos ya cargados siguen siendo válidos:

| Versión | Qué agrega |
| --- | --- |
| 1 | NPCs, ofertas, destinos, Rashid, imbuements, ítems referenciados, caché de imágenes |
| 2 | Columnas completas de `item`, las tablas de las demás categorías (ver `catalog.py`) y `dataset_table_count` |

Para un cambio nuevo: agrega `_migration_3` en `repository.py` y súmala a la lista de `ensure_schema`. No edites una migración ya publicada.

## Licencia de los datos

El contenido de TibiaWiki es [CC BY-SA 3.0](https://community.fandom.com/wiki/Help:Licensing): la API y la app tienen que citar TibiaWiki con un enlace. `wiki_url` va en cada fila para eso.
