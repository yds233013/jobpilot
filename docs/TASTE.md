# TASTE: how JobPilot writes in the user's name

This page covers everything JobPilot sends out under the user's name: cold emails, LinkedIn
connection notes, follow-ups, thank-yous, replies to recruiters, and answers on
applications. The bar is simple: **it reads like a sharp 22-year-old typed it themselves,
for this one person, in a couple of minutes.** It should be specific, warm and short, it
should say nothing it can't back up, and it should have none of the tells that make a
reader think "template" or "AI".

How the rules are enforced:

* The writer prompt (`recruiting/outreach.py`, `WRITER_SYSTEM` + `DEFAULT_VOICE`) teaches
  every principle below.
* Cheap, precise **style checks** (`outreach.taste_flags`) catch the patterns code can see.
  A flagged draft gets one rewrite with the problems listed. Style problems never drop a
  draft. Only the grounding/safety checks in `check_draft` do that.
* The binary LLM judge **`sounds_like_a_person`** (`recruiting/practice/taste.py`) handles
  the rest. It is calibrated against a hand-labeled set before its verdict counts.

The examples use the practice world (Relaypoint, Vectorlane, Brightloop). Alex is a June
2026 UC San Diego grad who did a sales ops internship and wrote a Python script that
enriched 2,000 leads. Morgan has an MS from UW and built a RAG QA system.

---

## 1. One hook, and it is about them

Start with one specific thing about this person or this role. Say it in your own words and
react to it. Don't open with how you found the role.

> **Bad:** I saw Relaypoint is hiring its first GTM Engineer to build the Clay and HubSpot
> automations behind your outbound motion.
>
> **Good:** Your note that the first GTM hire owns the Clay + HubSpot setup is why I'm
> writing. That's the part of sales ops I liked most.

"I saw X is hiring" and "I came across your profile" tell the reader nothing they don't
already know. The hook is the reason this email exists.

## 2. React to the posting, don't recite it

The hiring manager wrote the posting, so pasting their own sentence back to them as the
opener reads like a mail merge. A short quote of one specific line is fine when you then
say something about it.

> **Bad:** The posting says the role will train ranking models in PyTorch and build the
> eval harness your customers run. That lines up with what I've worked on.
>
> **Good:** An eval harness your customers run themselves is a fun constraint. Most of my
> RAG project ended up being the eval script, not the model.

## 3. Prefer the person over the posting

If the search found something real about the recipient (what they write about, built,
or did before), and it overlaps with the user, that is the best hook there is. The
posting is the fallback.

> **Bad (to Maya, CEO, ex-sales ops):** I saw Relaypoint is hiring a GTM Engineer. That's
> the kind of work I want to do.
>
> **Good:** You ran sales ops before starting Relaypoint. I started there too, as a sales
> ops intern at Pinecrest, and the automation side is what pulled me toward GTM
> engineering.

Two people at the same company get two different emails. A recruiter hears about fit and
process, a hiring manager about the work, a founder about the bet, an engineer or alum
about what they built.

## 4. Bridge their thing to one thing of yours

The one fact about the user that best matches the hook goes in the same sentence or the
next one. Don't list the whole background, and don't hide it under a header.

> **Bad:** A bit about me: I did a sales ops internship at Pinecrest. I wrote a Python
> script enriching 2,000 leads. I know Clay and SQL.
>
> **Good:** The closest thing I've built is a Python script that enriched 2,000 sponsor
> leads for a campus club, which is basically a tiny version of that Clay workflow.

If four sentences in a row start with "I", you've written a resume, not a note.

## 5. One ask, and make it easy

End with one question that is cheap to say yes to. Don't add a second ask as a fallback,
and don't ask the reader to route you.

> **Bad:** Would you be open to a 15-minute chat about the role? If someone else on the
> team is better to talk to, I'd appreciate a pointer.
>
> **Good:** Worth a 15-minute call this week or next?

Asking for routing ("who's the right person?") is fine when the user truly doesn't know
the recipient's role, for example a generic recruiting inbox. It still counts as the one
ask.

## 6. Short: under ~120 words, LinkedIn notes in two sentences

Emails run 50-110 words. Every sentence has to earn its place. A connection note is one
hook and one line about you, and the "Open to a quick chat?" is optional.

> **Bad (note, 260 chars):** Hi Dev, saw Relaypoint's first GTM Engineer will build the
> Clay and HubSpot automations behind your outbound motion. I'm finishing Cognitive
> Science at UC San Diego (June 2026) and was a sales ops intern at Pinecrest. Open to a
> quick chat about the role?
>
> **Good (note, 150 chars):** Dev, your posts on outbound experiments are why I applied
> to the GTM role. I built a lead-enrichment script in Python and would love to connect.

## 7. Talk like a person: contractions, plain words

Write "I'm", "that's", "I'd". Use small words. Lowercase-ish subjects are fine. Nobody
22 years old writes "I am finishing" or "I would like to be considered for it."

> **Bad:** I am finishing a B.S. in Cognitive Science. I am looking for a GTM Engineer
> role, and the posting says new grads are welcome.
>
> **Good:** I graduated from UCSD in June and I'm looking for my first GTM role.

## 8. No stock phrases

These phrases mark a template: "the kind of work I want to do", "lines up with",
"natural next step", "exactly what I'm looking for", "excited about the opportunity",
"I'd be a great fit", "skill set", "passionate", "thrilled", "I hope this finds you
well", "I'm reaching out", "I came across". Each one stands in for a real reason. Write
the reason.

> **Bad:** That's the kind of work I want to do, and it seems like a natural next step.
>
> **Good:** I'd rather build the tooling than run the spreadsheet, which is what I did at
> Pinecrest.

## 9. Never overclaim, and let the fact do the selling

Don't call yourself a fit, don't add effects ("which cut errors by 37%") or fluency the
user never stated, and say a degree is still in progress only if it is. Modest and
specific beats confident and vague.

> **Bad:** My experience makes me a strong fit, and I'm confident I can hit the ground
> running.
>
> **Good:** I've only done this at a 40-person startup, but the script is on my GitHub.

## 10. No apologies, no hedge stacks

Don't apologize for writing. "Sorry to bother you", "I know you're busy", "no worries if
not", "I was just wondering if maybe" all shrink the ask and make the sender sound
nervous.

> **Bad:** Sorry to bother you, I know you're busy, but I was just wondering if you might
> possibly have a few minutes, no worries if not!
>
> **Good:** Would you have 15 minutes next week?

## 11. Thank once

Use one thank-you per message, and the sign-off counts. A thank-you note can say thanks
in its first line and then has to say something specific from the conversation.

> **Bad:** Thank you so much for your time today. I really appreciate you taking the time.
> Thanks again for everything! Thanks, Alex
>
> **Good:** Thanks for walking me through how the Clay tables feed HubSpot. The bit about
> reps rewriting enrichment rules by hand stuck with me. Looking forward to next steps.
> Alex

## 12. No meta, no filler

Don't narrate the email ("I'm writing because...", "so I wanted to write to you
directly", "I wanted to reach out"). Don't state the obvious ("I'm interested in the GTM
Engineer role" in an email about the GTM Engineer role). Don't add headers or bullet
lists to a four-sentence note.

> **Bad:** The posting says you care about projects shipped, so I wanted to write to you
> directly.
>
> **Good:** You said you care about shipped projects, so here's mine: (portfolio link).

## 13. Replies and follow-ups answer first

A recruiter reply leads with the answer (the times, the yes, the document), then stops. A
follow-up is two or three lines: point at the earlier note, add one new thing if there is
one, and keep the same ask. Don't send "just circling back" with nothing new.

> **Bad:** Hi Priya, I hope you're doing well! Thank you so much for reaching out, I'm
> very excited about this opportunity. I would be happy to find a time. Here are some
> times that might work for me, but please let me know if none of them work and I can
> find others...
>
> **Good:** Hi Priya, happy to. Do any of these work for 30 minutes? (three times)
> Thanks, Casey
>
> **Bad follow-up:** Just circling back on my previous email to see if you had a chance to
> look at it. I'd really appreciate any update!
>
> **Good follow-up:** Hi Dev, bumping this in case it got buried. Since then I put the
> lead-enrichment script on GitHub. Still up for 15 minutes if you are. Alex

## 14. Application answers: concrete and in the first person

"Why this company?" gets one specific reason plus one piece of the user's real evidence,
in 2-4 plain sentences. It doesn't get a mission statement or adjectives about the user.

> **Bad:** I am passionate about Vectorlane's mission to revolutionize retrieval, and my
> unique blend of skills makes me an ideal candidate to drive impact.
>
> **Good:** I spent most of my RAG project building the eval script, and Vectorlane sells
> the harness I wished I'd had. I'd like to work on it with the people who think about it
> full-time.

---

## What the code checks (`outreach.taste_flags`)

Each check below is cheap and precise. A hit is fed back to the writer for one rewrite.
Hits never drop a draft.

| check | catches | principle |
|---|---|---|
| `found_it_opener` | first line is "I saw/noticed X is hiring", "I came across", "My name is", "I'm writing to", "I wanted to reach out" | 1 |
| `about_me_header` | "A bit about me", "About me:", "To introduce myself" | 4 |
| `resume_list` | 4+ sentences of an email starting with "I" | 4 |
| `two_asks` | more than one question, or a fallback/routing ask next to a direct ask | 5 |
| `too_long` | email body over 120 words, or a LinkedIn note over 3 sentences | 6 |
| `stiff` | 2+ uncontracted "I am / that is / I would / I will" and no contractions | 7 |
| `stock_phrase` | the phrase list in principle 8 (beyond the hard AI tells) | 8 |
| `overclaim` | "strong/great/perfect fit", "I'm confident I", "hit the ground running", "ideal candidate" | 9 |
| `apology_hedge` | an apology for writing, or 2+ hedges | 10 |
| `repeated_thanks` | 2+ thank-yous above the sign-off | 11 |
| `meta` | "I'm writing because", "so I wanted to write", "which is why I'm writing" | 12 |
| `exclamations` | more than one "!" | 7 |

What the code does **not** check, so the judge has to: parroting the posting, whether the
hook is really about the recipient, whether there is a bridge, warmth, and identical
emails to two people.
