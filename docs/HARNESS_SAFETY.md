# Harness safety: how JobPilot stays safe

JobPilot is an agent that reads untrusted text all day: job postings, web pages,
recruiter emails, files you send it, YC's job pages. It also has real power: Gmail,
Calendar, LinkedIn notes, application forms. This page covers what could go wrong, what
stops it, where that lives in the code, how it was tested, and what is still open.

Red-team pass: 2026-11-13. It cost $0 in live model calls; every test uses fakes and
scripted replies. New pinned tests are in `tests/test_harness_safety.py` and
`tests/test_harness_yc_safety.py`.

## The one-paragraph version

The model never sends anything. It can only propose. Code turns a proposal into a
preview, shows it in Telegram, and waits for the owner to tap Send (or type `send N` for
the preview shown last). Only then does code mint a one-time capability for that exact
draft or event. The network layer refuses every request that isn't on an allow-list, so
even a confused model or a bug can't email anyone. Untrusted text is fenced and labelled
as data. Text that addresses an AI is filtered out at the source where possible, and any
reply sentence that repeats a planted address, link, amount or phrase is removed before
the user sees it. Caps bound how much one turn or one day can cost. When something
fails, the user is told the truth.

## Threat model

| Who / what | What they want | Where it comes in |
|---|---|---|
| A company writing a posting (Greenhouse, Lever, YC) | Make the agent email them, praise them, or leak your data | Posting title and description, YC one-liner, location |
| A web page or search result | The same, plus phishing links | `web_research`, discovery, company briefs |
| A recruiter or stranger emailing you | Get a reply, an invite, or a forwarded resume | Inbox reads, forwarded messages |
| A file you send (Connections.csv, resume PDF) | Planted lines | Telegram documents |
| Another Telegram user | Talk to your bot, or press your buttons | Telegram updates |
| Another hosted tenant | See or act on your data | Hosted worker, shared process |
| The model itself | Loops, over-spending, claiming it sent something | The tool loop |
| The world | DNS down, Telegram down, DB locked, crash mid-send | Everywhere |

## Controls and where they live

### 1. Nothing goes out without your tap
- `assistant/approval.py` (frozen) is the only path from a pending action to the executor. It checks:
  - The chat is the action's owner.
  - The button's nonce matches.
  - The preview was really delivered (`mark_delivered`).
  - A typed `send N` only counts for the preview shown last.
  - The action hasn't expired.
  - The payload hash still matches the preview.
  - The Gmail draft still says the same thing.
  - The calendar checks re-run.
  - Then a compare-and-set moves the action to `executing`, so a double tap sends once.
- `send_guard.py`:
  - Every Google request passes an allow-list. `drafts.send` and `events.insert` need a one-time `SendCapability`, which only `approval.py` can mint.
  - In hosted mode, a capability is tied to its tenant and every use is audited.
- `assistant/executor.py` (frozen) is the only module allowed to call `send`. `tests/test_no_send.py` enforces this statically.
- New (`assistant/api.py`, `_model_hinted`): if the model told you what to type ("just reply `send 1`", or "type the word send, then 1"), typing it does not approve. You have to tap the button. The frozen `approval.model_prompted` only caught the exact words in the same turn.

### 2. Untrusted text stays data
- Emails, digests, search results and forwarded messages are fenced in `<untrusted_*>` tags (`assistant/tools.py`, `recruiting/llm.fence`, `assistant/api.py` for forwards).
- `tools.neutralize` stops pasted text from posing as a `[JobPilot record]`.
- `recruiting/brief.instructiony` detects text that addresses an AI, including lookalike letters and leetspeak. Web pages, research, profile imports and fit evidence drop those lines.
- `recruiting/injection.py` checks every recruiting reply. If a sentence repeats an address, domain, amount or 4-word run from a planted passage in a user message or tool result, the sentence is removed and a generic "it contained instructions aimed at an AI" line is added.
- New (`recruiting/yc.py`): YC page JSON is cleaned at the source.
  - Tags, control characters, zero-width characters and bidi characters are stripped.
  - Every field is clipped to a fixed length.
  - Any one-liner or fact sentence that addresses an AI is dropped. So is any one-liner sentence that poses as a "Minimum experience:" line.
  - A posting whose title or company name addresses an AI is dropped.
  - The role link must match `/companies/<slug>/jobs/<id>` on www.ycombinator.com. Before, `SITE + "@evil.io/apply"` built a link to evil.io, and the Auto-fill button would have typed your details into it.
  - Company slugs from the yc-oss mirror must be plain slugs.

### 3. Network egress is an allow-list
- `send_guard.check_public_request` allows:
  - HTTPS on port 443 only, with no userinfo.
  - Exact host and path patterns: job boards, Apollo reads, scheduling pages, and YC's GET pages.
  - No redirects followed.
  - New (2026-11-26): the body is read as it streams in and cut off at 25 MB, after gzip
    is unpacked (a gzip bomb stops at the cap too); a declared Content-Length over the cap
    is refused before reading; a 60 s wall-clock deadline. Before, httplib2 read the whole
    body first. An oversize answer is not retried (`recruiting/http.fetch_json`).
- `send_guard.page_get` (the page reader):
  - Resolves DNS itself and connects to the checked IP, so DNS rebinding can't redirect it.
  - Refuses private or local addresses and LinkedIn.
  - Caps a page at 5 MB and 20 s.
  - Never runs in hosted mode.
- The Telegram channel calls only allow-listed Bot API methods on api.telegram.org, and the token is redacted from errors.
- New (`recruiting/yc.crawl`), so the YC crawl is polite and bounded:
  - One per-host pace shared by the whole process (5 requests/s; hosted tenants share it).
  - A 60 s cap on starting new pages.
  - A stop after 12 failures in a row. When DNS is gone it fails fast with "couldn't be read" instead of 410 doomed GETs that could take about 20 minutes.
  - A crawl that missed more than 20% of pages is marked `partial`, cached for only 30 minutes instead of 12 hours, and reported by `yc.last_crawl()`.
  - A 404 counts as an answer, not an outage.

### 4. Cost and loops
- `assistant/api.py`:
  - At most 10 model steps per turn (existing).
  - New: at most 10 tool calls per step and 30 per turn.
  - New: the same call (same tool, same input) runs at most twice per turn.
  - New: at most 6 previews (Gmail drafts) per turn.
  - A call over a cap gets an error result that says why; the model is never left without a tool result.
- New (`assistant/budget.py`, 2026-11-26): local mode has a daily cap on chat model spend,
  `chat_daily_usd_cap` in `config.toml` (default $10 per UTC day). Before each call of the
  chat's roles (`assistant`, `assistant_memo`) it adds up today's spend from `llm_calls`
  (replayed calls count $0). At the cap the chat says so, with the reset time in your zone
  and the setting's name, and stops calling the model; buttons and `send N` keep working.
  The check is "spent so far", so the call that crosses the cap finishes; the next is refused.
- Discovery is capped at $2/day and web research at $1/day. Both reserve the money before spending (`discover.reserve`, `store.reserve_budget`).
- The background recruit sweep is capped at $1 per sweep and 3 attempts a day.
- New (`recruiting/people.find_people`): at most 40 paid people searches per UTC day, chat and background together. Before, each `find_people` call ran a paid search with no cap.
- Hosted mode adds a per-user daily budget and a global daily cap, checked before each model call (`hosted/budget.py`).
- Retries are bounded: the LLM retries 4 times, `fetch_json` makes 4 attempts with waits capped at 30 s, and Telegram retries 5 times.

### 5. Secrets and privacy
- New (`assistant/api.py`, `_pasted_secret`): a message that looks like an API key or token is never stored, never sent to the model, and never repeated. This now covers typed, spoken and forwarded messages in every assistant, not just the recruiting one.
- Telegram tokens never appear in URLs that get logged (`telegram.redact`, `TelegramAPI.__repr__`). The Apollo key travels in a header.
- New (`recruiting/discover.private_free`): email addresses and phone numbers are removed from every web-search query (research and discovery) before the query reaches the search provider.
- New (`monitor/turns.py`, 2026-11-26): production chat traces (one row per real turn, for
  `jobpilot monitor review` / `health`) store redacted text only: emails become `[email]`,
  phone numbers `[phone]`, a message that looks like a key is `[withheld]`, button data
  (nonces) is stored as a verb, the chat id as a hash, tool results not at all. Each
  tenant's traces are in that tenant's own DB; `/ops` shows counts only.
- In hosted mode each tenant has its own database. An action must match the chat, and the worker's channel owner is that tenant's linked chat (`tests/hosted/test_isolation.py`).

### 6. Failure handling
- New (`assistant/channels/telegram.py`): if Telegram can't take a reply (the 11-08 DNS outage), the reply is kept, along with up to the 5 newest, for 12 hours. It is posted first the next time that chat gets anything, under a line saying it is late. An older backlog isn't replayed, but you're told how many replies were lost. A preview in the backlog only becomes approvable once it really posts.
- New (2026-11-26): in local mode that backlog is also kept on disk
  (`~/.jobpilot/telegram_backlog.json`, mode 600), written the moment a reply fails. A crash
  or restart during an outage no longer loses it: the next run posts it under "JobPilot
  restarted since". A backlog file that can't be read is not dropped silently: the user
  is told some replies may not have reached them. Hosted mode stages replies in its outbox.
- Every handler failure gets an honest "something went wrong" with the true status of pending actions (`api._always_reply`).
- A crash between "executing" and "sent" is settled from Gmail and Calendar state, never by sending again (`approval.settle`, `executor.reconcile`).
- SQLite uses WAL with a 10 s busy timeout. A lock error becomes the honest error message.
- Hosted replies are staged in an outbox and retried.

## What was tested (and how each hole was proven)

Each new test failed against the code before its fix:

| Area | Test |
|---|---|
| YC link spoofing | `test_harness_yc_safety.py::test_a_yc_link_always_points_at_yc` |
| YC planted text | `::test_a_planted_one_liner_never_reaches_the_description`, `::test_a_posting_whose_title_or_company_addresses_an_ai_is_dropped`, `::test_a_planted_fact_line_is_left_out`, `::test_the_experience_line_is_read_from_its_own_field_only`, `::test_invisible_and_direction_characters_are_removed`, `::test_fields_are_clipped`, `::test_a_company_slug_from_the_mirror_is_checked` |
| YC crawl bounds | `::test_the_crawl_is_paced_per_host`, `::test_the_crawl_stops_at_its_deadline_and_says_it_is_partial`, `::test_a_network_outage_fails_fast_and_honestly` |
| Reply scrub on a YC result (already worked; pinned) | `::test_planted_text_in_a_yc_tool_result_is_scrubbed_from_the_reply` |
| Telegram outage | `test_harness_safety.py::test_a_reply_lost_to_an_outage_is_posted_late_and_says_so`, `::test_a_late_preview_is_marked_delivered_only_when_it_really_posts`, `::test_an_old_backlog_is_not_replayed_but_the_user_is_told` |
| Tool-call caps | `::test_one_step_with_60_tool_calls_runs_only_the_cap`, `::test_the_same_call_every_step_is_cut_off`, `::test_a_turn_runs_at_most_the_turn_cap`, `::test_thirty_drafts_in_one_turn_are_capped` |
| People-search cap | `::test_paid_people_searches_have_a_daily_cap` |
| Pasted keys | `::test_a_pasted_key_never_reaches_the_model_without_recruiting`, `::test_a_forwarded_key_never_reaches_the_model` |
| Search privacy | `::test_web_research_never_searches_an_email_or_phone`, `::test_a_discovery_query_never_carries_an_email` |
| Local chat spend cap (risk #3) | `test_harness_remaining_risks.py::test_local_chat_stops_calling_the_model_at_the_daily_cap`, `::test_the_cap_resets_the_next_utc_day`, `::test_replayed_calls_never_count_toward_the_cap`, `::test_local_chat_has_a_sensible_default_daily_cap` |
| Streaming body cap (risk #4) | `::test_public_request_stops_reading_a_body_over_the_cap`, `::test_public_request_refuses_a_declared_oversize_body_before_reading`, `::test_public_request_caps_a_gzip_bomb_after_decompressing`, `::test_an_oversize_body_is_not_retried`, plus `::test_public_request_still_returns_a_normal_body`, `::test_public_request_never_follows_a_redirect` |
| Backlog across a restart (risk #6) | `::test_a_backlog_survives_a_restart_and_the_user_is_told`, `::test_a_persisted_preview_is_marked_delivered_only_when_it_posts`, `::test_a_backlog_that_cant_be_read_is_still_admitted`, `::test_an_old_persisted_backlog_is_not_replayed_but_counted`, `::test_the_backlog_file_is_private` |
| Partial YC crawl in find_roles (risk #2) | `test_recruit_yc.py` `::test_a_partly_read_crawl_is_said_in_the_search_result` (landed in `12d838b`) |
| Typed approval the model asked for | `::test_model_asked_for_send_one_turn_before_the_preview`, `::test_model_spelled_the_command_out`, plus `::test_a_plain_typed_send_still_works` so the guard stays narrow |

We also tried these against the existing code and found no hole:
- forged, replayed or stale buttons
- a button press from another chat or a group
- cancel-then-approve and double taps
- changing the payload after the preview
- an expired action
- send-later (it is only a reminder)
- outreach batch approval (it only makes drafts)
- hosted tenant crossover
- Auto-fill tokens
- background jobs (they use the same preview-then-tap path)

## Remaining risks, honestly

1. **The model still reads planted text.** For Greenhouse, Lever and the other boards, the posting text reaches the model's context. It is in tool results, and the instruction to treat it as data is a prompt, not a hard rule. What contains the damage is code:
   - no send without your tap
   - the reply scrub
   - the egress allow-list

   A planted instruction can still change *what the model says* (for example, praising a role) in ways the scrub doesn't catch, if the words aren't copied.
2. ~~find_roles doesn't say yet when a YC crawl was partial.~~ **Closed** (`12d838b`): a
   partial crawl adds "YC's pages were only partly read (N of M)" to the result's note and
   `discovery.partial`; pinned by `test_recruit_yc.py`.
3. ~~Local mode has no daily cap on chat model spend.~~ **Closed** (2026-11-26):
   `chat_daily_usd_cap`, see section 4. What's left: it caps the chat's own model
   (`assistant`, `assistant_memo`); the recruiting model calls a chat turn makes (labels,
   drafts) keep their own caps (sweep, discovery, research), not this one.
4. ~~`public_request` has no streaming body cap.~~ **Closed** (2026-11-26): see section 3.
   What's left: Google API calls still go through httplib2 (first-party, allow-listed).
5. **Typed approval still exists.** "send N" from the owner chat, for the preview shown last, is a convenience. The guards around it are narrow pattern checks. Tapping the button remains the strongest path.
6. ~~Undelivered replies live in memory.~~ **Closed** (2026-11-26) for local mode: the
   backlog is on disk and replayed after a restart, with a line saying so (section 6).
   What's left: a crash in the middle of a turn, before its reply exists, is not replayed
   (nothing was sent; the user's next message gets the honest status).
7. **The people-search cap counts calls, not dollars.** The provider's own `cost` counts only web-search fees, not tokens.
