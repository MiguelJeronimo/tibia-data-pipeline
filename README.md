# tibia-data-pipeline

Job semanal que lee **TibiaWiki** con [tibiawiki-sql](https://github.com/Galarzaa90/tibiawiki-sql), valida los datos y publica en **Turso** una versión nueva y completa del dataset. El backend [`tibia-merchants-api`](https://github.com/MiguelJeronimo/tibia-merchants-api) solo lee la versión activa, y la app Android nunca habla con Turso.

```
TibiaWiki ──► tibiawiki-sql (SQLite temporal) ──► validar ──► Turso (dataset N, staging) ──► active_dataset = N
                                                                                          └─► backend /api/v2 ──► app
```

Contenido:

- [Qué datos publica](#qué-datos-publica)
- [Puesta en marcha](#puesta-en-marcha)
- [Qué hace cada ejecución](#qué-hace-cada-ejecución)
- [Versiones del dataset](#versiones-del-dataset)
- [Configuración](#configuración)
- [Dónde se ejecuta](#dónde-se-ejecuta)
- [Esquema y modelo ER](#esquema-y-modelo-er)
- [Consultas para el backend](#consultas-para-el-backend)
- [Cambios de esquema (migraciones)](#cambios-de-esquema-migraciones)
- [Desarrollo](#desarrollo)
- [Problemas frecuentes](#problemas-frecuentes)
- [Licencia de los datos](#licencia-de-los-datos)

## Qué datos publica

Todas las categorías de tibiawiki-sql 9.0.0. No se guarda ninguna imagen, solo su URL real en la wiki (`image_url`), y cada artículo lleva su `wiki_url`.

| Categoría | Tablas | Filas (dry-run 18 dic 2026) |
| --- | --- | --- |
| NPCs | `npc`, `npc_offer`, `npc_destination`, `rashid_position` | 1231 NPC (99.8 % con coordenadas), 13 527 ofertas, 161 destinos, 7 días de Rashid |
| Imbuements | `imbuement`, `imbuement_material` | 72 imbuements, 144 materiales |
| Ítems | `item`, `item_attribute`, `item_sound`, `item_store_offer`, `item_proficiency_perk`, `item_key` | 9628 ítems, 21 604 atributos |
| Criaturas | `creature`, `creature_ability`, `creature_max_damage`, `creature_sound`, `creature_drop` | 2115 criaturas, 19 455 entradas de loot |
| Hechizos | `spell` | 195 |
| Misiones | `quest`, `quest_danger`, `quest_reward` | 369 misiones |
| Casas | `house` (con `x/y/z`) | 995 (994 con coordenadas) |
| Outfits y mounts | `outfit`, `outfit_quest`, `mount` | 136 outfits, 254 mounts |
| Otros | `achievement`, `charm`, `book`, `world`, `game_update` | 585, 24, 1226, 292 y 701 |

En total son unas 95 000 filas por versión. La generación tarda unos 3 minutos. La primera ejecución además resuelve unas 13 500 URLs de imagen (unos 4 minutos); en las siguientes solo se piden las de artículos editados.

## Puesta en marcha

1. **Crear la base en Turso** (una vez):

   ```bash
   turso auth login
   turso db locations                              # elige la región más cercana a tu backend
   turso group create tibia --location <código>
   turso db create tibia-data --group tibia
   turso db show tibia-data --url                  # -> TURSO_DATABASE_URL
   turso db tokens create tibia-data               # -> TURSO_WRITE_TOKEN (solo para este job)
   turso db tokens create tibia-data --read-only   # -> token del backend
   ```

   No hace falta crear tablas: el job aplica el esquema y sus migraciones en cada ejecución.

2. **Agregar los secrets** en GitHub: **Settings → Secrets and variables → Actions → New repository secret**.

   | Secret | Valor |
   | --- | --- |
   | `TURSO_DATABASE_URL` | La salida de `turso db show tibia-data --url` |
   | `TURSO_WRITE_TOKEN` | La salida de `turso db tokens create tibia-data` |

3. **Probar**: en **Actions → Publicar dataset semanal → Run workflow**, primero con `dry_run` marcado (genera y valida sin escribir) y luego sin marcar (publica).

4. **Backend**: configura el token de solo lectura y lee siempre la versión de `active_dataset` (ver [Consultas para el backend](#consultas-para-el-backend)).

## Qué hace cada ejecución

1. **Esquema**: aplica las migraciones pendientes (`schema_migration`).
2. **Generar**: `tibiawikisql==9.0.0 generate --skip-images --skip-deprecated` con todas las categorías, en un SQLite temporal.
3. **Transformar** (`extract.py`): convierte ese SQLite a nuestro modelo. Si tibiawiki-sql renombra o quita una columna, falla aquí con un mensaje claro y no publica nada.
4. **Validar** (`validate.py`), antes de escribir en Turso:
   - **aborta** si hay menos de `MIN_NPCS` NPC, si menos de `MIN_COORDINATE_RATIO` de los NPC tiene coordenadas, si faltan posiciones de Rashid, si hay ids duplicados, o si el número de NPC, de imbuements o de filas de cualquier tabla con 20 filas o más cae más de `MAX_DROP_RATIO` frente a la versión activa;
   - **corrige y avisa**: las coordenadas fuera del mapa se guardan como `NULL`, y las filas que apuntan a ítems, criaturas, misiones u outfits inexistentes se descartan.
5. **URLs de imagen** (`images.py`): pide a la API de MediaWiki (`prop=imageinfo`, lotes de 50) la URL de `File:<título>.gif` (NPCs, ítems, criaturas, hechizos y mounts) y `File:<título>.png` (imbuements y charms). Reutiliza la caché `image_cache`, salvo para los artículos editados, y lo vuelve a pedir todo cada `IMAGE_FULL_REFRESH_DAYS`.
6. **Cargar y activar** (`repository.py`): inserta todo con un `dataset_id` nuevo en estado `staging`, cuenta las filas en Turso, guarda los conteos en `dataset_table_count` y, si cuadran, cambia `active_dataset` con **una sola sentencia**.
7. **Limpiar**: conserva la versión activa y la anterior (`KEEP_DATASETS=2`) y borra las más viejas.

Códigos de salida: `0` publicado, `1` fallo (red, Turso, esquema de tibiawiki-sql u otra carga en curso), `2` validación fallida (no se publicó nada), `3` configuración inválida.

## Versiones del dataset

Cada ejecución publica una **versión completa** con `dataset_id = AAAAMMDDhhmmss` (UTC); nunca se actualiza una versión publicada.

| Estado (`dataset.status`) | Significado |
| --- | --- |
| `staging` | Se está cargando. El backend nunca la lee |
| `active` | La que apunta `active_dataset`. Hay exactamente una |
| `retired` | La anterior, que se guarda para poder volver atrás |

- **Por qué no sobrescribir**: la HTTP API de Turso no permite una transacción larga (ventana de 5 s). Con versiones, el backend nunca ve tablas a medias.
- **Si algo falla** durante la carga, se borra la versión en `staging` y la activa no cambia.
- **Volver atrás** a la versión anterior, a mano:

  ```sql
  UPDATE active_dataset SET dataset_id = (SELECT max(id) FROM dataset WHERE status = 'retired') WHERE k = 1;
  ```

- **Dos ejecuciones a la vez**: una carga en `staging` más reciente que `STAGING_LOCK_HOURS` bloquea otra (código 1). Las más viejas se consideran abandonadas y se borran.

## Configuración

Todo se configura con variables de entorno (ver `.env.example`).

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `TURSO_DATABASE_URL` | obligatoria | URL de la base (`libsql://` o `https://`) |
| `TURSO_WRITE_TOKEN` | obligatoria | Token con escritura |
| `KEEP_DATASETS` | `2` | Versiones que se conservan, incluida la activa |
| `MAX_DROP_RATIO` | `0.10` | Caída máxima por tabla frente a la versión activa |
| `MIN_NPCS` | `1000` | Mínimo absoluto de NPC |
| `MIN_COORDINATE_RATIO` | `0.95` | Proporción mínima de NPC con coordenadas |
| `IMAGE_FULL_REFRESH_DAYS` | `30` | Cada cuánto se vuelven a pedir todas las URLs de imagen |
| `STAGING_LOCK_HOURS` | `3` | Antigüedad a partir de la cual una carga en `staging` se considera abandonada |
| `GENERATE_TIMEOUT_MINUTES` | `90` | Tiempo máximo de tibiawiki-sql |
| `WORK_DIR` | `/tmp/tibia-pipeline` | Carpeta temporal del SQLite |

## Dónde se ejecuta

Usa **una sola** de estas opciones para publicar.

### GitHub Actions (actual)

| Workflow | Cuándo | Qué hace |
| --- | --- | --- |
| `weekly.yml` "Publicar dataset semanal" | Miércoles 12:00 UTC y a mano (con la opción `dry_run`) | Ejecuta el job con los secrets. Usa `concurrency` para no solapar ejecuciones; si falla, GitHub avisa por correo |
| `ci.yml` "CI" | Cada PR y cada push a `main` | Corre los tests y construye la imagen Docker. No usa token ni toca Turso |

### Dokploy (alternativa)

1. Crea un servicio **Compose** apuntando a este repo (`docker-compose.yml`) con `TURSO_DATABASE_URL` y `TURSO_WRITE_TOKEN` en sus variables.
2. Despliega: el contenedor queda en espera (`idle`).
3. En **Schedules**, crea un job de tipo Compose sobre el servicio `pipeline` con el comando `python -m tibia_pipeline run` y un cron, por ejemplo `0 12 * * 3`.
4. Desactiva el workflow semanal de GitHub.

Dokploy ejecuta los schedules con `docker exec`, por eso el contenedor tiene que estar corriendo. Sin Dokploy, sirve un cron del host con `docker compose run --rm pipeline run`.

## Esquema y modelo ER

Todas las tablas de datos llevan `dataset_id`. Las relaciones son lógicas: las garantiza el pipeline (validación + conteo de filas), no `FOREIGN KEY` declaradas, y toda relación entre tablas de datos incluye también el `dataset_id`. El diagrama se genera con `python -m tibia_pipeline er` y un test comprueba que este README está al día.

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
| `dataset`, `active_dataset` | Versiones y la vigente (úsala como `ETag`) |
| `dataset_table_count` | Filas por tabla de cada versión (para validar caídas) |
| `npc` | Nombre, job, raza, ciudad, `x/y/z` absolutos o `NULL`, `status` (`active`/`event`) |
| `npc_offer` | `kind = 'sell'` el NPC vende, `'buy'` el NPC compra; `price` en `currency_item_id` (casi siempre Gold Coin) |
| `npc_destination` | Viajes del NPC, precio y notas |
| `rashid_position` | `day` 0 = lunes … 6 = domingo, ciudad, ubicación y `x/y/z` |
| `imbuement`, `imbuement_material` | Tier, tipo, efecto, slots y los ítems con su cantidad |
| `item` y `item_*` | Todos los ítems con precio, peso, clase y tipo; atributos (clave/valor), sonidos, ofertas de la Store, perks de proficiency y llaves |
| `creature` y `creature_*` | Vida, experiencia, armadura, resistencias (`modifier_*`), bestiary; habilidades, daño máximo, sonidos y loot con probabilidad |
| `spell` | Palabras, maná, nivel, vocaciones, cooldowns |
| `quest`, `quest_danger`, `quest_reward` | Requisitos, criaturas peligrosas e ítems de recompensa |
| `house` | Ciudad, calle, tamaño, camas, renta y `x/y/z` |
| `outfit`, `outfit_quest`, `mount` | Cosméticos y cómo se consiguen |
| `achievement`, `charm`, `book`, `world`, `game_update` | Resto de categorías |
| `image_cache`, `schema_migration` | Internas del job |

El detalle de las columnas de las tablas de categorías está en `src/tibia_pipeline/catalog.py`.

## Consultas para el backend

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

-- Dónde cae un ítem (loot)
SELECT c.name, c.image_url, d.chance, d.min, d.max
FROM creature_drop d
JOIN creature c ON c.dataset_id = d.dataset_id AND c.id = d.creature_id
WHERE d.dataset_id = :ds AND d.item_id = :item
ORDER BY d.chance DESC;

-- Quién compra y quién vende un ítem
SELECT n.name, n.city, n.x, n.y, n.z, o.kind, o.price
FROM npc_offer o
JOIN npc n ON n.dataset_id = o.dataset_id AND n.id = o.npc_id
WHERE o.dataset_id = :ds AND o.item_id = :item;

-- Casas para dibujar en el mapa
SELECT id, name, city, rent, size, beds, x, y, z FROM house WHERE dataset_id = :ds AND x IS NOT NULL;

-- Rashid hoy (el backend calcula el día con el server save de Tibia)
SELECT city, location, x, y, z FROM rashid_position WHERE dataset_id = :ds AND day = :day;
```

## Cambios de esquema (migraciones)

`schema_migration` guarda qué versiones del esquema ya se aplicaron, y `DatasetRepository.ensure_schema` aplica las que falten al empezar cada ejecución. Cada migración es idempotente y **nunca borra tablas ni columnas**: los datos ya cargados siguen siendo válidos y no hace falta limpiar la base.

| Versión | Qué agrega |
| --- | --- |
| 1 | NPCs, ofertas, destinos, Rashid, imbuements, ítems referenciados y caché de imágenes |
| 2 | Columnas completas de `item`, las tablas del resto de categorías (`catalog.py`) y `dataset_table_count` |

Para un cambio nuevo, agrega `_migration_3` en `repository.py` y súmala a la lista de `ensure_schema`. No edites una migración ya publicada.

## Desarrollo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest

python -m tibia_pipeline run --dry-run          # genera y valida sin escribir en Turso (~3 min)
python -m tibia_pipeline run --db ./tibiawiki.db  # reutiliza un SQLite ya generado
python -m tibia_pipeline er [--keys-only]       # imprime el diagrama ER
```

| Módulo | Responsabilidad |
| --- | --- |
| `config.py` | Lee y valida las variables de entorno |
| `generate.py` | Ejecuta tibiawiki-sql |
| `extract.py` | SQLite de tibiawiki-sql → modelo propio; comprueba columnas |
| `catalog.py` | Describe las tablas espejo (columnas, imagen, referencias) |
| `validate.py` | Reglas de publicación, sin red ni base de datos |
| `images.py` | URLs de imagen con caché y reintentos |
| `turso.py` | Cliente de la HTTP API de Turso (`/v2/pipeline`) |
| `repository.py` | Esquema, migraciones, carga, activación y limpieza |
| `pipeline.py` | Orquesta los pasos; todas las dependencias se inyectan |
| `er.py` | Genera el diagrama ER |

Los tests corren el SQL real contra SQLite (libSQL es compatible) y construyen el fixture con el esquema real de tibiawiki-sql 9.0.0.

**Agregar o cambiar una tabla de categoría**: edita `catalog.py`, agrega la migración que cree la tabla o la columna, regenera el diagrama del README con `python -m tibia_pipeline er` y ajusta los tests.

**Subir tibiawiki-sql**: está fijada en `pyproject.toml` porque la 9.0 renombró columnas. Al subirla, corre un `--dry-run`: si cambió alguna columna que usamos, `extract.py` lo dirá.

## Problemas frecuentes

| Síntoma | Causa y solución |
| --- | --- |
| Código 3, "TURSO_DATABASE_URL y TURSO_WRITE_TOKEN son obligatorias" | Faltan los secrets en el repo o en Dokploy |
| "Turso rechazo el token (revisa TURSO_WRITE_TOKEN)" | Token vencido o de solo lectura: crea uno con `turso db tokens create tibia-data` |
| Código 2 con "caída > 10 %" | La wiki cambió mucho o tibiawiki-sql dejó de parsear algo. Revisa el log; si el cambio es legítimo, sube `MAX_DROP_RATIO` para esa ejecución |
| Código 1, "hay una carga en curso" | Otra ejecución está cargando. Espera, o pasa `STAGING_LOCK_HOURS` |
| Código 1, "faltan ... columnas" | Cambió el esquema de tibiawiki-sql: actualiza `extract.py` o `catalog.py` |

## Licencia de los datos

El contenido de TibiaWiki es [CC BY-SA 3.0](https://community.fandom.com/wiki/Help:Licensing): la API y la app tienen que citar TibiaWiki con un enlace. Cada artículo lleva su `wiki_url` para eso.
