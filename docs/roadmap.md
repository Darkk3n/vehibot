# Roadmap after v1.0

v1.0 covers the MVP (registration, vehicles, policy and registration card, events, maintenance plans with reminders, natural-language queries, field-level encryption). This roadmap adds eight milestones in four releases. Each milestone is one or more GitHub issues (feature template, with acceptance criteria), each with its own branch and PR that closes it, following the usual rules: ports agreed in a PR first, `/code-review` (plus `/security-review` when it touches handlers, IAM, encryption or logging), README "Progress" updated.

## Where we are (15/12/2026)

`vehibot-prod` is live on **v1.1.1**: demo bot webhook set, web page published, stack termination protection on, smoke checks green.

| Release | Date | What changed | Prod deploy |
|---|---|---|---|
| **v1.0** | 14/12/2026 | MVP; includes the CodeDeploy fix so `live` aliases can read the rollback alarms (PR #32). | ✅ First prod deploy, both approvals, smoke checks passed. |
| **v1.1** | 14/12/2026 | Brand mark in the web chat header (PR #36). | ❌ Blocked by the drift check: the `field-key` grants are separate `AWS::IAM::RolePolicy` resources, and drift detection reported them as `ADD` on `MotorRole` and `WebchatRole`, though nothing changed outside the template. Nothing was deployed. |
| **v1.1.1** | 14/12/2026 | Fix: the drift check skips a role's inline policy only when it matches an in-sync `RolePolicy` of the same stack on that role; any other difference still blocks (PR #37). Ships the v1.1 web change. | ✅ No drift, smoke checks passed. |

Still open from stage 5:

- **First canary in prod.** v1.1 and v1.1.1 changed only the web page and `scripts/deploy_gate.py`, not function code, so CodeDeploy had no new version to shift. The first release that changes function code or configuration (M1) runs `Canary10Percent5Minutes` for real: watch it and the rollback alarms. Once M2 sets `APP_VERSION` from the tag, every release changes the configuration, so every prod release runs the canary.
- Public page URL, cost summary and demo video in the README.

**Release numbering.** The `v1.1` tag went to the web logo, so the milestone releases move up one number. Fixes between milestones ship as patch tags (`v1.2.1`, …) through the same `production` approval.

**Current AWS cost.** Gross usage for 1–14/12/2026 (dev and prod, before credits) was about **US$0.50**, leaving out US$0.06 of Cost Explorer API calls made by hand to measure it. That is roughly US$1.10 for the month at the current test traffic. Bedrock is about 86 % of it (US$0.43: ~1.12 M input and ~22 k output tokens on Nova 2 Lite); then KMS (US$0.06). S3, API Gateway and DynamoDB together cost under one cent; Lambda, SQS and CloudFront nothing. The project is on the FREE plan, so the net bill is US$0. Nova 2 Lite through the `us.` profile bills about **US$0.33 per million input tokens and US$2.75 per million output tokens** (from our own usage). The model cost is driven by input: every Converse call resends the system prompt and tool schemas.

## Release plan

| Release | Milestones | Why this order |
|---|---|---|
| **v1.2** | M1 Onboarding and trust · M2 What's new | Every new user goes through M1; M2 is how existing users find out about v1.2 and later releases. |
| **v1.3** | M3 Richer policy · M4 Vehicle features · M7 Fuel log | M3 and M4 extend entities that already exist; M7 is the most frequent thing a user will log, and it starts the cost history. |
| **v1.4** | M5 Car wash · M6 Feedback | M5 needs a new interval unit and reminder rule; M6 (rating, suggestions and reactions to replies) is worth more once users have had time to use M1–M5. |
| **v1.5** | M8 Fuel ticket photo | The first image input: it changes the MVP scope, so it ships on its own, after M7 has proved the data model by text. |

Cross-cutting rules for every milestone:

- **Fixed text, not the model.** Welcome, help, privacy, what's-new and the human check are fixed strings in code (Mexican Spanish), sent without calling Bedrock. Cheaper, predictable, and nothing to invent.
- **Few tools.** Nova 2 Lite with `maxTokens` 400 does worse as the tool list grows. Prefer new optional arguments on existing tools (`guardar_poliza`, `registrar_vehiculo`, `registrar_servicio`) over new tools. New tools are listed per milestone.
- **Never invent data.** The bot never supplies insurer phone numbers, wash frequencies or treatment intervals from the model's own knowledge; only what the user saved, or defaults defined in code.
- **Scope.** `CLAUDE.md` "MVP scope" is updated in the v1.2 PR so these features are in scope. Still out: voice, photos of the car or the policy, insurer integrations, WhatsApp. The one exception is the fuel ticket photo (M8), which both of us agree on before its PR and record in `CLAUDE.md`.

---

## M1 Onboarding and trust (items 1, 2, 4)

### 1. Human check for new users

Telegram does not let bots talk to bots, so the risk is scripted user accounts that flood the bot and run up Bedrock cost. A simple challenge before registration is enough.

- **When:** the first message from a Telegram id with no channel identity and no valid check. Registered users never see it.
- **How:** the bot replies with a question and an inline keyboard of 4 emoji buttons: *"Para empezar, confirma que eres persona: toca el 🚗"* (the target emoji and the order change each time). Tapping the right one passes. Inline buttons are easier on the phone than typing and can't be answered by copying the text.
- **Limits:** 3 wrong answers block new challenges for 1 hour. The challenge expires in 10 minutes. Anything typed while the check is pending gets the challenge again, never the engine.
- **No model call** until the check passes: this is also the cost guard.
- **Web chat** needs no check: its login code comes from `/web` in Telegram, which requires a registered owner.

Data:

| Item | PK | SK | Attributes | TTL |
|---|---|---|---|---|
| Pending challenge | `CHANNEL#telegram#<telegramId>` | `CHALLENGE` | `answerHash`, `attempts`, `blockedUntil` | 10 min (1 h when blocked) |
| Passed check | `CHANNEL#telegram#<telegramId>` | `VERIFIED` | – | 24 h (registration writes the identity before it expires) |

`registrar_usuario` refuses when there is no `VERIFIED` item (checked in code, not by the model).

Channel changes (security review): the webhook accepts `callback_query` updates as well as messages (same secret check and `update_id` dedupe); `setWebhook` sets `allowed_updates` to `["message", "callback_query"]`; the engine answers the callback (`answerCallbackQuery`) and edits the challenge message. No new IAM: the webhook and engine roles already have the table actions they need.

### 2. Welcome and capabilities

- **After the check passes**, a fixed welcome: who VehiBot is, what it can do (in 5–6 short bullets with an example phrase each), the privacy line from item 4, and then *"¿Cómo te llamas?"* to start registration.
- **Commands**, registered with `setMyCommands` so they show in Telegram's menu:
  - `/start` — the welcome again (also what Telegram sends on first contact).
  - `/ayuda` — what VehiBot can do, with examples.
  - `/privacidad` — how data is protected (item 4).
  - `/novedades` — what's new (M2).
  - `/web` — already exists.
- **Natural language:** "¿qué puedes hacer?" goes through a new tool `mostrar_ayuda` that returns the same fixed text, so the model doesn't paraphrase or add capabilities that don't exist. The capability list lives in one place in code, used by `/ayuda`, the welcome and the tool.

### 4. Telling users their data is safe

Shown in the welcome, in `/privacidad`, and once, the first time the user saves a sensitive value. Draft:

> 🔒 **Tus datos están protegidos.** Tu placa, VIN, número de póliza y de tarjeta de circulación se guardan cifrados (AES-256, con llaves de AWS KMS). En la base de datos solo existe la versión cifrada: ni el equipo de VehiBot puede leerla. Solo se descifran para mostrártelos a ti, y cada vez queda registrado. Nunca compartimos tu información.

The wording must stay true to what the system does (see `docs/security.md`): it does not say "nobody can ever access it" (project admins can change the key policy through a reviewed PR), and it does not cover non-sensitive data such as aliases or service history, which are stored without field encryption (still encrypted at rest by DynamoDB). The first-save notice adds an owner flag `privacyNoticeShownOn`.

**Done when:** a new Telegram account sees the challenge, passes it, gets the welcome, registers; `/ayuda`, `/privacidad` and "¿qué puedes hacer?" answer with the fixed text; a scripted wrong answer three times is blocked for an hour; no Bedrock call before the check.

**Owners:** Gerardo (webhook callbacks, commands, texts, `mostrar_ayuda`); Francisco (challenge items, `registrar_usuario` guard, ports).

---

## M2 What's new (item 3)

- **Release notes in code:** `application/release_notes.py` holds one entry per release: version, date, 2–4 bullets, and one "pruébalo" phrase the user can copy (*"Prueba: «¿qué teléfono marco si choco?»"*). The deploy sets `APP_VERSION` from the tag.
- **Shown on the next message, not broadcast.** The owner profile gets `lastSeenRelease`. On the first message after a release, the reply comes first, then a short "Novedades de VehiBot v1.3" note, and `lastSeenRelease` is updated. Users who don't write don't get it until they do.
  - Why not a push to everyone: it needs a list of all users, which is a table scan or a new cross-owner index plus a broadcast function and role. It also sends messages to people who didn't ask. If we want it later, it's a separate milestone (sparse `GSI2` on the Telegram link, a `broadcast` function invoked by hand, Telegram's 30 messages/second limit).
- **`/novedades`** shows the latest entry at any time. New users don't get the note (the welcome already covers everything); registration sets `lastSeenRelease` to the current version.
- **Opt out:** "no me avises de novedades" sets `releaseNotes = off` on the profile.

**Done when:** after a deploy with a new `APP_VERSION`, an existing user's next message gets the note once; `/novedades` works; a new user doesn't get it.

**Owners:** Gerardo (note in the reply, command); Francisco (profile attributes, `APP_VERSION` in the deploy workflows).

---

## M3 Richer insurance policy (item 9)

The policy already has insurer, number (encrypted), start and expiry. Add the data a user needs **at the moment of an accident**:

| Attribute | Example | Stored |
|---|---|---|
| `claimsPhone` | Siniestros 800 911 2000 | Clear (insurer's public number) |
| `assistancePhone` | Asistencia vial | Clear |
| `coverage` | `amplia` \| `limitada` \| `rc` | Clear |
| `agentName` | – | Clear |
| `agent_phone_ct` | – | Encrypted (a person's phone: new `SensitiveField.AGENT_PHONE`, same KMS key and context rules, audited reveal) |
| `deductiblePct`, `premiumMxn` | 5 %, $14,500.00 | Clear, optional |

- `guardar_poliza` gets these as optional arguments; a new tool `actualizar_poliza` changes one field without re-entering the whole policy (optimistic locking as usual).
- **Accident card:** "choqué", "¿a quién le hablo?", "tuve un siniestro" → one reply with the vehicle alias, insurer, claims phone, policy number (placeholder, revealed and audited), coverage and expiry, plus *"Si hay lesionados, llama primero al 911."* If the policy has no claims phone, the bot says so and offers to save it; it never looks one up or guesses.
- Phone numbers are validated (10 digits, or 800/01-800 numbers) in the domain.
- Logs never contain phone numbers.

**Done when:** a user saves claims phone and coverage, asks "choqué, ¿qué hago?" and gets the card with the real numbers; with no phone saved, the bot offers to save it.

**Owners:** Francisco (entity, encryption of the agent phone, repository); Gerardo (tool arguments, accident-card prompt and tests).

---

## M4 Vehicle features (item 6)

Example: "mi Jetta es Comfortline, blanco, usa Premium, rines de aluminio, tiene cerámico".

| Attribute | Example | Notes |
|---|---|---|
| `trim` | Comfortline | Version/trim, up to 40 chars |
| `color` | Blanco | Up to 30 chars |
| `fuelType` | `magna` \| `premium` \| `diesel` | The fuel the vehicle uses; M7 uses it as the default for each fill-up |
| `features` | `["rines de aluminio", "quemacocos"]` | Free tags, up to 10, 40 chars each |
| Protective treatments | Cerámico, PPF | See below |

**Treatments** are a new item, because they have dates and care schedules:

| Item | PK | SK | Attributes |
|---|---|---|---|
| Treatment | `USER#<userId>` | `TREATMENT#<vehicleId>#<kind>` | `kind` (`ceramic_coating` \| `ppf` \| `wax` \| `other`), `description`, `appliedOn`, `provider`, `warrantyUntil` |

- A treatment with `warrantyUntil` goes into `GSI1` like a document, so the daily reminders warn before the warranty ends.
- Treatment upkeep (e.g. ceramic maintenance) is a normal maintenance plan only if the user asks for one; we don't define default intervals for treatments, since they vary by product.
- Tools: `registrar_vehiculo` and a new `actualizar_vehiculo` take `version`, `color`, `gasolina`, `caracteristicas`; new `registrar_tratamiento`. The bot doesn't guess the fuel type from the make and model; it asks, or leaves it empty. `consultar_vehiculo` returns the new fields (new values in `campos`).
- None of these are sensitive: no encryption.

**Done when:** the example sentence above is saved in one or two turns, "¿de qué color es mi Jetta?" and "¿qué tratamiento tiene?" answer from the record, and a warranty end shows up in the daily reminder.

**Owners:** Francisco (entity, treatment item, GSI1 entry); Gerardo (tools, prompt).

---

## M5 Car wash (item 7)

- **Log a wash:** `registrar_servicio` with `kind = wash` (cost optional, e.g. "lo lavé hoy, $150"). No new tool.
- **Wash reminder, opt-in:** "recuérdame lavarlo cada 2 semanas" creates a `wash` maintenance plan. Plans today accept km and months, so the interval gains `days` (`MaintenanceInterval(days=14)`; at least one of km, months, days).
- **Its own reminder rule.** The documents/plans rule (warn 15 days ahead, resend every 7 days) doesn't fit a 14-day cycle: the plan would always be "due soon". Wash plans:
  - warn only on the due date or after (no 15-day window);
  - resend after 3 days if not logged, at most twice, then wait for the next wash;
  - appear in the same daily message as the rest, as one line ("🧼 Ya toca lavar el Jetta (último lavado: 28/11/2026)").
- Logging a wash resets the plan and its `GSI1SK`, like any service event.
- No default: the bot asks how often; if the user doesn't know, it suggests every 2 weeks as a starting point and says it can change.
- "¿Cuándo lo lavé?" and "¿cuánto he gastado en lavados?" answer from the events (the spend total is a simple sum over the vehicle's `EVENT#` items of kind `wash`).

**Done when:** a user logs a wash, sets "cada 2 semanas", gets the reminder on the due day, gets at most two resends, and logging a new wash resets it.

**Owners:** Francisco (interval days, reminder rule, reminders function); Gerardo (prompt and tool descriptions).

---

## M6 Feedback (item 5)

Two signals: a rating the bot asks for now and then, and the reactions users leave on individual replies without being asked.

### When to ask

The ask must not get in the way. An **interaction** is a user message that got a successful reply (errors and the human check don't count). The owner profile keeps `interactionCount`, `lastFeedbackAskedOn` and `feedbackDeclines`.

Ask only when **all** hold:

1. `interactionCount` ≥ 10 for the first ask, then every 40 more;
2. at least 3 days since registration;
3. at least 30 days since the last ask (60 if the user dismissed it last time);
4. the last reply finished a task (it saved or answered something; not in the middle of a question like "¿qué alias?");
5. the previous reply was not an error.

After 3 dismissals in a row, never ask unprompted again; `/opinion` still works.

### What to ask

1. After the reply, a separate message with an inline keyboard: *"¿Qué tan útil te ha sido VehiBot?"* ⭐1 … ⭐5, plus "Ahora no".
2. After a rating: *"¿Qué función te gustaría que tuviera VehiBot?"* (free text, optional, "Omitir" button). The next message is taken as the answer only while this question is pending (10-minute TTL), and doesn't go to the engine.
3. *"¡Gracias! Lo leemos todo."*

### Data and reading it

| Item | PK | SK | GSI2PK / GSI2SK | Attributes |
|---|---|---|---|---|
| Feedback | `USER#<userId>` | `FEEDBACK#<isoTimestamp>#<ulid>` | `FEEDBACK` / `<isoTimestamp>#<userId>` | `rating`, `suggestion`, `appVersion`, `interactionCount` |

- The suggestion text goes through the same scrubbing as conversation turns (sensitive values become `[dato guardado]`), is capped at 500 characters and is never logged.
- The rating is also emitted as a CloudWatch metric (EMF, dimensions `Env`, `appVersion`): average and count per release with no table reads.
- The team reads suggestions with a small script in `scripts/` that queries `GSI2` with a human login. The `motor` role only writes feedback; it gets no `Query` on `GSI2`. New `GSI2` on the table is a template change (security review).

### Reactions to replies

The user reacts to a bot reply in Telegram (👍, ❤, 👎…) and we store it with what that reply was about. It shows how each answer landed, not just the overall opinion.

- **Silent:** a reaction gets no reply, never reaches the model and doesn't count as an interaction.
- **Sentiment in code:** a fixed table in `domain` maps each emoji to `positive` (👍 ❤ 🔥 👏 🎉 🙏), `negative` (👎 😢 😡 🤬 💩 🤮) or `neutral` (everything else, including custom emoji). The emoji is stored too, so the table can change later.
- **Changing or removing it:** one item per bot message, holding the latest reaction. Removing it sets the sentiment to `none` (no physical deletes). SQS can deliver out of order, so an update older than the stored one (reaction date, then `update_id`) is ignored.
- **Knowing which reply it was:** a reaction carries only the message id. `sendMessage` returns that id, so the `ChatChannel` port returns the ids it sent and the engine saves a small context item per message (a long reply split in several messages shares one `requestId`). If saving it fails, log it and go on; never resend the reply.
- **No context item, no record:** reactions to the user's own messages, or to replies older than 30 days, are ignored.

| Item | PK | SK | GSI2PK / GSI2SK | Attributes | TTL |
|---|---|---|---|---|---|
| Reply context | `USER#<userId>` | `REPLY#telegram#<messageId>` | – | `replyRequestId`, `tools` (names only), `outcome` (`answered` \| `saved` \| `asked` \| `no_record` \| `error`), `appVersion`, `sentAt` | 30 days |
| Reaction | `USER#<userId>` | `REACTION#telegram#<messageId>` | `REACTION` / `<reactedAt>#<userId>` | `emoji`, `sentiment`, `reactedAt`, `reactionUpdateId`, plus the reply context copied from above | – |

- **Privacy:** neither item holds the user's message or the bot's reply. Logs carry the sentiment and `requestId`, never the Telegram id. `/privacidad` gains a line saying that reactions are saved to improve the bot.
- **Metrics (EMF, dimensions `Env`, `appVersion`):** replies sent by `outcome`, and reactions by sentiment as they arrive. The current totals come from the items, since a changed reaction is counted again in the metric.
- **Channel changes (security review):** the webhook accepts `message_reaction` from private chats only, with the same secret check and dedupe; the queue message gains a type; `setWebhook` adds `"message_reaction"` to `allowed_updates`, because Telegram doesn't send it by default. No new IAM actions: the engine already has Get/Put/Update on the table.
- **Out for now:** the web chat, and reactions to daily reminders (the reminders role can't write new items).

### Later: admin evaluation

Not part of v1.4; it becomes its own milestone once there is data. The goal is for the team to see how users feel and whether the bot is helping. The items and metrics above are captured from the start, so most of this can be answered from day one of v1.4:

| Question | From |
|---|---|
| How do users feel? | Positive and negative share of reactions, average rating, trend per release |
| Do they interact? | Replies sent per week and the share that get a reaction. Active users need a new count (see below) |
| Which responses work? | Sentiment by tool and by `outcome` |
| Is the bot helping? | Share of replies that end in `answered` or `saved` against `no_record` or `error`, from the replies metric |

- Few people react, and mostly when very happy or annoyed: always show the number of reactions next to a percentage, and read it together with `outcome`.
- Starts as an extension of the feedback script (`GSI2`, human login). An admin page needs its own access control, so it's a separate decision. Results are aggregated; no Telegram ids, names or vehicle data.
- Active users can't be counted from this data without a table scan: the milestone has to add a source for it (for example a daily activity item in `GSI2`).

**Done when:** a test user reaches the threshold and gets the rating at the end of a finished task; rating and suggestion are stored and the metric shows up; dismissing pushes the next ask 60 days out; `/opinion` works anytime; a 👍 on a reply is stored with its tools and outcome, changing it to 👎 updates the same item, removing it leaves `none`, and none of the three triggers a reply or a Bedrock call.

**Owners:** Gerardo (asking flow, buttons, `/opinion`, `message_reaction` updates, message ids from `sendMessage`); Francisco (counters, feedback, reply context and reaction items, sentiment table, `GSI2`, metrics, script).

---

## M7 Fuel log (item 8)

"Cargué 40 litros, $960, el odómetro marca 52,300" → one fill-up saved.

| Item | PK | SK | Attributes |
|---|---|---|---|
| Fill-up | `USER#<userId>` | `FUEL#<vehicleId>#<occurredOn>#<fuelId>` | `occurredOn`, `liters`, `costMxn`, `pricePerLiter` (computed if missing), `odometerKm`, `fullTank` (default true), `fuelType` (`magna` \| `premium` \| `diesel`), `source` of the data (`text` \| `ticket`) |

- **Fuel type:** taken from the vehicle's `fuelType` (M4) when the user doesn't say it. If the user names a different one ("le puse Premium" to a Magna car), it's saved as said, and the bot mentions the vehicle is set to Magna once, without blocking. With no `fuelType` on the vehicle, the bot asks the first time and offers to save it on the vehicle.
- **Its own prefix, not `EVENT#`:** fill-ups are weekly, and mixing them into the service history would bury the services in `consultar_historial`.
- **Odometer:** a fill-up with km updates the vehicle's odometer through the same rule as `actualizar_kilometraje` (it can't go backwards, and km-only plans warn under 1,000 km). A fill-up without km is fine; it just doesn't count for fuel economy.
- **Fuel economy (km/l):** from one full tank to the next: km driven ÷ liters loaded in between. Shown only with at least two full-tank fill-ups with km; otherwise the bot says it needs more data instead of estimating.
- **Questions it answers:** "¿cuánto gasté en gasolina este mes?", "¿cuánto rinde mi Jetta?", "¿cuándo cargué la última vez?", "¿a cuánto me salió el litro?". Totals are sums over the vehicle's `FUEL#` items (a query on one owner's partition, no scan).
- **Tools:** new `registrar_carga` and `consultar_gasolina` (totals per period, km/l, last fill-ups). `registrar_carga` asks for the vehicle when there are several, as usual.
- Not sensitive: no encryption. Ticket data such as card digits, RFC or the station's address is never asked for or stored.

**Done when:** three fill-ups by text, two of them full tank with km, give a correct km/l and monthly total; a fill-up with lower km than the odometer is refused with a clear message.

**Owners:** Francisco (entity, item, km/l rule in `domain`, odometer update); Gerardo (tools, prompt, answers).

---

## M8 Fuel ticket photo (item 8, second part)

The user sends a photo of the ticket and the bot fills in date, liters, total and fuel type.

- **Flow:** photo in Telegram → the webhook enqueues it like a message (it already only passes the update along) → the engine downloads it with `getFile` → asks the model to read it → replies with what it read, *"Leí: 14/12/2026, 40.12 L de Magna, $963.00. ¿Lo guardo para el Jetta? Si quieres, dime el kilometraje."* → saves only after the user says yes (or corrects a value).
- **Always confirm before saving.** Nova models invented data in our earlier tests; a misread total must not go into the history silently. Values that don't fit (price per liter outside a sane range, date in the future, liters over 150, a fuel type different from the vehicle's `fuelType`) get pointed out.
- **Reader: Nova 2 Lite's image input** through the same Converse call (an `image` block). It needs no new AWS service and no new IAM grant, since the engine already invokes that model; check before the PR that Nova 2 Lite in our `us.` profile takes images. Alternative if it reads tickets badly: Textract `AnalyzeExpense`, which is built for receipts, at about US$0.01 per page, but it adds a service, a grant without resource-level scoping, and a new entry in `docs/prerequisites.md`.
- **The photo is not stored.** It lives in the engine's memory for one request and is discarded; no S3 bucket, nothing in the conversation turns (they store "[foto de ticket]"). Only the extracted numbers are saved, with `source = ticket`. Tickets can carry card digits and an RFC: the prompt asks for date, liters, total and fuel type only, and the tool accepts nothing else.
- **Limits:** one photo per message, Telegram's compressed version (a few hundred KB), ticket-only: a photo that isn't a fuel ticket gets *"Solo puedo leer tickets de gasolina"*. Photos with any other intent are still out of scope.
- **Security review:** new update type in the webhook and engine (photo), an outbound download from Telegram with the bot token, a new model input. Logs record only that a photo was processed, never its content.

### Cost per photo

Read the ticket in **its own Converse call**: a short extraction prompt, the image, no tool schemas, `maxTokens` about 150. Then hand only the extracted numbers to the normal engine loop. If the image went into the tool-use loop instead, it would be resent on every iteration together with the system prompt and all the tools.

Estimate with the prices above (US$0.33 per million input tokens, US$2.75 per million output tokens). A Telegram compressed photo is at most 1280 px on its long side, and Nova counts an image of that size as roughly 1,500–2,600 input tokens.

| Approach | Input tokens | Output tokens | Cost per photo |
|---|---|---|---|
| Dedicated read call (recommended) | ~2,300 (image + ~300 prompt) | ~100 | **~US$0.001** |
| Image inside the tool-use loop (2–3 calls with prompt and tools) | ~15,000–18,000 | ~300 | ~US$0.006 |
| Textract `AnalyzeExpense` (alternative) | – | – | US$0.01 per page |

The "sí, guárdalo" reply after the reading is an ordinary text turn, the same cost as an M7 fill-up typed by hand. Lambda (a few more seconds on the engine to download the photo), SQS (the queue carries only the Telegram `file_id`, never the image) and data transfer from Telegram stay inside the free tier. Since the photo is not stored, it adds no S3 or DynamoDB cost.

What it adds to the bill, with each user sending one ticket a week (~4 photos a month), on top of today's ~US$1.10 a month:

| Users | Photos per month | Dedicated read call | Image in the loop | Textract |
|---|---|---|---|---|
| 10 (demo) | 40 | +US$0.04 (~+4 %) | +US$0.24 | +US$0.40 |
| 100 | 400 | +US$0.40 | +US$2.40 | +US$4.00 |
| 1,000 | 4,000 | +US$4.00 | +US$24.00 | +US$40.00 |

At demo scale the increase is a few cents and is covered by the FREE plan credits. As the user count grows, the photo cost stays small next to the text conversation, which already sends several thousand input tokens per turn. Before the PR, check the real numbers in dev: log the `usage.inputTokens` and `usage.outputTokens` that Converse returns for 5 real tickets (the numbers only, never the image), and keep the budget alert as it is.

**Done when:** a real Pemex/other-station ticket photo gives the right values in the confirmation, a "no, fueron $980" correction is saved, a non-ticket photo is refused, and nothing of the image remains in DynamoDB, S3 or the logs.

**Owners:** Gerardo (photo updates, download, model prompt, confirmation flow); Francisco (security review, `CLAUDE.md` scope change, measuring the real cost per photo in dev against the estimate above).

---

## Open points

- M8 changes the "no images" rule in `CLAUDE.md`: agree on it as a team before starting it.
- First prod canary: it runs on the first release that changes function code (expected v1.2). Watch the rollback alarms during the 5 minutes.
- M6 reactions: Telegram's docs say the bot must be an administrator to get `message_reaction`, and we found nothing there about private chats. Confirm with the test bot that they arrive in a one-to-one chat before building it. If they don't, use 👍/👎 inline buttons under the reply.
- M6 admin evaluation: judging the wording of a reply would mean storing its text, scrubbed and with the user's consent. Not planned; decide it with the admin milestone.

## Decisions

- M1: the human check uses emoji buttons (inline keyboard), not a typed answer. The `callback_query` support it needs is reused by M6.
- M2: release notes are shown on the user's next message only. No push to every user for now.
- Item 8 is the fuel log: M7 by text, M8 from a ticket photo.
- Releases: the `v1.1` tag went to the web logo, so the milestones ship as v1.2–v1.5; fixes go out as patch tags.
- M8 reads the ticket in a dedicated Converse call without tools, not inside the tool-use loop (about 6× cheaper per photo).
- M6: reactions to replies are part of the feedback milestone (v1.4), stored without message text. The admin evaluation comes later, as its own milestone.
