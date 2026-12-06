"""Application configuration, data-folder location and persistent settings.

Data lives in a clearly identified per-user folder (Decision 174A). The chosen
location is remembered in a small pointer file so the user can move it.
If the folder is missing, the app explains the problem rather than silently
creating a replacement (Decision 175B).
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

from app import edition as _edition

# v0.11.0: two products from one code base; v0.16.0 names: CamJr (Student) and CamJr Studio (app/edition.py)
APP_NAME = _edition.app_name()
APP_ID = _edition.app_id()
APP_VERSION = "0.18.0"
# Updates are published as GitHub Releases of this public repository (no account or key needed).
GITHUB_REPO = "edtonic-app/camjr"

# Shown once after an upgrade and in Settings > About.
WHATS_NEW = {
    "0.18.0": [
        "The tutor is now inside CamJr. Pick what to learn, press Start and have the lesson as a chat in the app - no more "
        "copying a prompt into another website. Lessons are paid with your credit; the screen shows the credit left after "
        "every message.",
        "When the lesson ends the tutor writes the session report and CamJr records your progress, exactly as before. If you "
        "close the app part-way, the chat is kept on this computer and comes back from Home > Unfinished sessions.",
        "The teaching instructions and the question and mark-scheme material now stay on Edtonic's server. Only what is needed "
        "for your lesson is used; your own records and your chat stay on this computer.",
        "CamJr Studio: Settings > Premium tutor > Lessons on the server... sends the tutor charter and the lesson content "
        "to the server (Publish to server), and can show the exact brief the server builds for any objective.",
    ],
    "0.17.0": [
        "CamJr now has accounts. A parent or guardian signs in with Google, adds their child, reads and agrees to how "
        "CamJr looks after the child's information (required before anyone under 18 can use it), pays a small amount by UPI "
        "that becomes the child's credit, and links the computer. The child does not need a Google account.",
        "A child's account can be used on up to 3 computers. Settings > Premium tutor > Account lets a parent add a child, "
        "remove a computer, or take consent back (this deletes the child's profile and unlinks their computers).",
        "CamJr stays closed until a computer is linked. Once linked it works without the internet.",
        "Credit that a computer had before accounts moves to the child when the parent links it.",
        "CamJr Studio: Learners and credit now shows each child, the parent's email, consent and linked computers, and lets "
        "you remove computers or switch consent on by hand.",
    ],
    "0.16.9": [
        "New names. The company is Edtonic (edtonic.com); the learner's app is CamJr and the content tool is CamJr Studio. "
        "The program, its window titles, installers, shortcuts, reports and messages all use the new names.",
        "Your data is safe. On the first start the data folder is copied to its new name (CamJr, CamJr Studio), checked "
        "database by database, and the old folder is left exactly as it was - delete it yourself once you have seen that "
        "everything is there. If the copy cannot be made, the app opens the old folder as before and tries again next time.",
        "Premium now talks to api.edtonic.com. Learners who were signed in keep their account and credit - the old server "
        "address still works and is treated as the same server.",
        "The Google Drive library folder may be renamed to CamJr Library in Drive; the app finds it by its saved id.",
        "Updates keep working: this release is also attached under the old installer names for computers that still have "
        "the old app.",
    ],
    "0.16.8": [
        "CamJr Studio Settings are content-only now: the privacy notice, the copy-paste tutor per subject, demo/student "
        "data, exporting or deleting student data, wellbeing and the revision planner are gone (CamJr keeps them).",
        "Premium tutor card moved to the top, with the multiplier and how many tutor models are set at a glance, and three "
        "buttons: Tutor models and multiplier, Learners and credit, OpenRouter vs learners.",
        "Learners and credit: find an account, write a name, add credit, pause / unpause, read its history.",
        "OpenRouter vs learners: what OpenRouter says the key spent next to what the app recorded and charged, the "
        "OpenRouter credit left and when it runs out (with an OpenRouter management key), month-by-month and per learner, "
        "and the UPI top-ups.",
        "CamJr: Top up with UPI - when the owner switches it on, the Premium tutor card shows a QR code and payment page "
        "(Razorpay); the credit is added by itself once the payment goes through.",
    ],
    "0.16.7": [
        "Premium tutor: the three levels are now called Lite, Standard and Premium, and each subject has its own "
        "AI model in each level - chosen for what that subject needs, with a clear step up from Lite to Premium.",
        "Settings > Premium tutor connects this computer and shows its balance and which subjects each level is "
        "ready for.",
        "CamJr Studio: Levels and prices sets one model per subject per level (Fill in suggested models puts in "
        "the owner's table), how much each level thinks, and what learners pay - OpenRouter's cost x 2.5 by "
        "default, changed whenever you like.",
        "A message is charged its real cost even when it costs more than was set aside, never more than the "
        "balance.",
    ],
    "0.16.6": [
        "New lesson brief. Past papers, worksheets and textbooks are now context for the AI tutor, never questions "
        "for the student: the tutor writes every question new, modelled on the examples, and solves it before "
        "asking it.",
        "The brief now teaches how to teach: Socratic questioning, inquiry, worked examples with fading, "
        "self-explanation, error analysis and retrieval, and an adaptive Bloom ladder (when to move up, stay or "
        "go down a level).",
        "Scope comes from the textbook and workbook content linked to the objective; stretch work comes only at the "
        "end, after the in-scope check is passed, and takes at most about a fifth of the lesson.",
        "Only the learner's records for the objective being taught and its direct prerequisites go into the brief.",
        "Complete mark schemes (every row), extracted diagrams and tables, and the Cambridge mark-scheme "
        "conventions are included. English passages are always newly written, with numbered lines.",
        "Reports: a real past-paper question, or a question copied from an example, is sent to Review instead of "
        "counting. A new question counts when the tutor recorded the mark scheme it marked against and nothing "
        "was flagged.",
    ],
    "0.16.5": [
        "Curriculum viewer: the page now shows also when the AI wrote the number printed in the book (for example "
        "p. 21 in a 20-page chapter file). The app finds the right page by the item's own words, or by the page "
        "numbers printed on the pages, and says how it found it.",
    ],
    "0.16.4": [
        "Scanned PDFs no longer stay at \"0/3 pages\": pages read by text recognition now count as pages with text.",
        "Documents whose AI answer was pasted (for the whole document or a page range) now show the AI step as done. "
        "Before, they could stay \"pending\" however often the answer was pasted.",
        "Much faster Cockpit and Triage: the duplicate check no longer compares every document with every other one "
        "each time (about 9 s with 600 documents, now well under a second, and instant until something changes).",
        "Faster: Library > Repository builds its cards in small batches, and Studio no longer refreshes a hidden "
        "screen after every change. Slow screen actions are written to the log.",
        "Curriculum: click any linked item of a syllabus point to see exactly what it is - the text the AI took, the "
        "answer or linked mark scheme, why it is linked, and the page(s) of the original it comes from (only those "
        "pages, not the whole PDF).",
    ],
    "0.16.3": [
        "CamJr Studio has a new look: a dark command center with four tabs - Cockpit, Triage, Vault and "
        "Curriculum - and a pipeline strip that shows at a glance how many documents wait for the AI step, "
        "checking, duplicates or readable text.",
        "Cockpit: one card per subject with a square for every syllabus point (green ready, amber thin, red "
        "empty) and the biggest syllabus gaps to fix first.",
        "Triage: everything waiting for a decision in one queue - items, links and prerequisites to check, "
        "possible duplicates and documents with no readable text. Keys: A approve, R reject, C correct, S skip.",
        "Vault: every document with its pages, extracted items and pipeline state; switch to Items or full-text "
        "search with the words found highlighted.",
        "Curriculum: every syllabus point grouped by strand, with what textbook, workbook and paper content is "
        "linked to it.",
        "Settings, Import and the older screens are under the gear and the ... menu.",
    ],
    "0.16.2": [
        "Fixed: Library > Overview showed \"Something went wrong\" after going back to the subjects and opening one "
        "again.",
    ],
    "0.16.1": [
        "CamJr Studio opens on Library > Overview: one tile per subject with the state of its content (ready, "
        "thin, empty), then one card per syllabus point showing the textbook, workbook / worksheet and paper "
        "content linked to it, missing mark schemes and what still waits to be checked. It fills in by itself as "
        "the AI step processes your PDFs.",
        "CamJr Studio no longer shows Today, Learn, Progress or Review. Verification and All items are now in "
        "Library.",
        "Workbooks are now kept apart from worksheets when the AI step files a document.",
        "Premium credits: new computers get no starter credit unless you set one in Settings > Premium credits.",
    ],
    "0.16.0": [
        "New name: the learner's app is now CamJr, and the Studio's app is CamJr Studio, with a new icon. "
        "Your learning records, library, settings and updates are unchanged.",
        "The Start menu and desktop shortcuts are renamed; the old shortcuts are removed.",
    ],
    "0.15.5": [
        "Sessions now use the mark scheme from a paper's separate mark-scheme document (linked by the AI step), so "
        "the tutor marks with the official answers.",
        "What the AI rates high or medium confidence is accepted automatically; only low confidence waits in "
        "Review > Verification, where Correct... lets you edit and accept. Older confident items: Accept them now. "
        "(Switch on the Verification page.)",
        "New Review > All items: find any question or mark scheme at any time - by its ID from a report, words, "
        "question number or document - see its history, and correct, accept, reject, set aside or bring it back.",
    ],
    "0.15.4": [
        "Import a folder... (Library > Repository): every PDF in a folder and all its subfolders - for Google Drive, "
        "choose the Drive folder on this computer. Files already in the library are skipped, so running it again "
        "adds nothing twice.",
        "Find missing files... (More actions, the AI window and Empty cards): choose a folder and every missing "
        "original found there - recognised by its contents, whatever its name - is put back on its card.",
    ],
    "0.15.3": [
        "AI step: the pages PDF is now also made when the original is not on this computer but is in the shared "
        "Drive folder or exists as an identical copy in the library.",
        "If the pages PDF still cannot be made, the window says why (original not kept, not a PDF, or not found) "
        "instead of just greying out Show pages PDF.",
        "Scanned PDFs (pictures of pages, no text): the AI step now uses the text Windows read from them "
        "(Library > Knowledge).",
        "New Empty cards button in Library > Repository: cards with no text and no work done, sorted into "
        "\"nothing usable\" (ticked for removal), \"scanned - can still be read\" (Read scans now) and \"ready for "
        "the AI step\". Removing makes a backup first; processed documents are never listed.",
    ],
    "0.15.2": [
        "Fixed: Copy prompt failed with \"Permission denied\" when an earlier pages PDF was still open in a PDF "
        "viewer. The app now writes a new copy instead (name-2.pdf). The same fix applies to the pages file for "
        "sessions.",
        "Fixed: Library > Duplicates - Open showed \"'bool' object has no attribute 'stored_path'\" and Rename did "
        "nothing useful. Open now also works when one copy's original is not on this computer (it opens the "
        "identical copy, or the one in the shared Drive folder).",
    ],
    "0.15.1": [
        "AI step: answers where the AI used its own field names (for example \"type\" and \"text\") are now "
        "understood, so questions and their diagrams, tables and equations are no longer left out.",
        "Mark-scheme rows (answer, part marks, guidance) are kept even though they have no question wording - "
        "this is why all 29 rows of the Maths April 2024 mark scheme were left out.",
        "Anything still left out says exactly why and which fields the AI sent.",
        "If most of the AI's new items cannot be used, the window says \"don't apply yet\" and what to ask the AI.",
    ],
    "0.15.0": [
        "Import as many files as you like, duplicates included: identical files are kept, not refused.",
        "New Library > Duplicates: documents that may be the same, side by side with Open buttons to compare. "
        "Same document deletes the copy without processed work (a processed document always stays); Not the same "
        "is remembered, and you can rename either one there.",
        "Every document card shows its two steps - AI and Verify - as buttons. Click them any time, also to redo.",
        "The AI step window always says what to do next and picks up the AI's answer by itself when you copy it.",
        "Next AI step (top of the Repository) opens the next document that still needs it. The older AI tools are "
        "under More actions > Older AI tools.",
    ],
    "0.14.2": [
        "When a file is already in the library, the import now says where: its title, subject, whether it is "
        "archived or deactivated, or an older version - even if the Library's filters hide it.",
        "Classify with AI: question wording printed in mark schemes is kept as questions; general instructions to "
        "examiners are left out; setting an item aside starts unticked.",
        "Classify with AI: hover over a proposed change to see the wording - old and new side by side.",
        "AI answers with curly quotes, single quotes or extra commas are now accepted.",
        "Library > Repository > More actions > Rename... gives a document a clearer title.",
    ],
    "0.14.1": [
        "Fixed: Classify with AI showed \"'bool' object has no attribute 'strip'\" when Paste AI answer was pressed.",
    ],
    "0.14.0": [
        "Pilot: AI classification (Studio). Library > Repository > select a paper or mark scheme > More actions > "
        "Classify with AI (pilot).",
        "The AI says what the document is, what each stored item really is (for example a mark-scheme answer that "
        "was stored as a question), adds anything missing, links questions to Cambridge objectives with their "
        "Bloom level, and records diagrams, tables and equations.",
        "You see every proposed change with its reason and untick what you disagree with. Corrections are kept as "
        "new versions of the same item; nothing is deleted.",
        "Once a paper and its mark scheme are both classified, each question is linked to its mark-scheme answer "
        "and examiner guidance.",
    ],
    "0.13.0": [
        "Student computers no longer need the Google Drive app. A Student computer that uses the shared folder "
        "switches over by itself after the Studio's next publish - nothing to copy or click. (Other computers can "
        "load a connection file made in the Studio's Settings > Google Drive.)",
        "From then on new content arrives by itself through Google Drive, with no Google account on the Student "
        "computer. Learning records stay exactly as they are.",
        "The content in Google Drive is encrypted: only computers with your connection file can open it.",
        "Every publish on the Studio now also sends the content to Google Drive for the Student computers.",
    ],
    "0.12.0": [
        "The library is now a permanent question bank. Every question and mark scheme you already have is kept, "
        "with the same ID it always had.",
        "Each book, paper or worksheet can say who wrote it: official Cambridge, school-created or AI-generated "
        "practice (Library > Repository > More actions > Written by).",
        "Room for what comes next: links from questions to their mark schemes and examiner guidance, and "
        "diagrams, graphs, tables and equations taken from the pages.",
        "Nothing is removed without your reason: deleting a source always makes a backup first, keeps the "
        "original file, and records why in a change log. The same applies when the Studio installs content "
        "over changes that were never published.",
        "New on the Studio: Library > Repository > More actions > Check library against Drive. It shows how every "
        "original stands next to Drive and changes nothing.",
    ],
    "0.11.1": [
        "The mode button at the bottom of the sidebar is gone in both apps: each app has one fixed mode. "
        "Demo data is still in Settings > Data.",
        "CamJr no longer shows the Library. The curriculum and questions arrive with the content from the "
        "Studio (Get content).",
    ],
    "0.11.0": [
        "Two apps from now on. CamJr is the learner's app: it is always a Student computer and no longer "
        "contains the Studio's tools. CamJr Studio is a separate app for the Studio computer only.",
        "Learning records, books and settings on learners' computers stay exactly as they are; CamJr "
        "keeps updating itself as before.",
        "CamJr Studio is installed once, by hand, on the Studio computer. On its first start it offers to copy "
        "the library you built in CamJr on that computer (CamJr's own copy is not changed).",
        "Each app updates itself from its own installer.",
    ],
    "0.10.1": [
        "Fix: a computer that installed content as a Student and was then made the Studio showed \"Newer content "
        "is in the master folder\" with Get latest content greyed out. It now starts from the content it has.",
    ],
    "0.10.0": [
        "Studio computers can now connect to your Google account: Settings > Google Drive connection. A setup "
        "guide walks you through the one-time steps; then Connect, Allow in the browser, and Test connection.",
        "The app only sees the folder it creates (CamJr Library), never the rest of your Drive. Your sign-in "
        "is stored protected by Windows on each Studio computer.",
        "Nothing changes for publishing yet: it keeps using the Drive-for-desktop folder until the Google "
        "connection has been tested and you agree to switch over.",
    ],
    "0.9.3": [
        "No more windows flashing while the app starts: about twenty small pieces of the window were briefly "
        "shown on their own before being put in place. Fixed at the cause.",
        "Choosing Standalone, Studio or Student now takes effect as soon as you click it. Studio and Student ask "
        "for the Google Drive folder first; the sidebar shows the new mode straight away.",
        "Each mode shows only what it needs: on a Student computer, Verification and the Improvement log (managed "
        "on the Studio) are hidden; Drive options are hidden when the computer is Standalone.",
    ],
    "0.9.2": [
        "A start-up screen in the app's own look covers everything while the app opens, so no windows flash "
        "on screen. The main window appears once it is ready.",
        "Settings > Shared content: choose Standalone, Studio or Student with three clear buttons instead of a "
        "drop-down list, and Save now says what was saved.",
    ],
    "0.9.1": [
        "\"This computer only\" is now called Standalone, in the sidebar and in Settings. Nothing else changes.",
    ],
    "0.9.0": [
        "New: Library > Knowledge. Search every book, paper and mark scheme at once and see the page each match "
        "is on. Open the original with one click.",
        "Scanned papers become searchable: pages without text are read with the text recognition built into "
        "Windows. Nothing extra is installed and no AI is used.",
        "Documents are prepared by themselves in the background after the app opens and after you add books. "
        "Your books, questions, mark schemes and the Process with AI queue are unchanged.",
        "The first step towards the self-organising library: the database gains room for chapters, tags, links "
        "between papers and mark schemes, duplicate checks and your decisions. A backup is made before the update.",
    ],
    "0.8.0": [
        "Brand-new Today and Learn screens, built from the approved design: less text, clear icons, each "
        "objective with a short name and a colour-coded code badge.",
        "Light and dark mode - switch with the sun/moon button at the bottom of the sidebar.",
        "Learn: pick a subject, a strand, a chapter, then an objective on the path - with your progress on each "
        "step and Start right there.",
        "Short names for objectives: Library > Curriculum > Short names with AI (copy, paste, done).",
        "Progress, Review, Library and Settings keep their current screens for now and follow the dark mode; "
        "their redesign comes next. Settings > Classic layout brings back the old screens if you need them.",
    ],
    "0.7.0": [
        "A new look: calmer colours, clearer type, a sidebar with icons and review counts, and each subject with its "
        "own colour throughout. Long explanations moved into tooltips.",
        "Home puts today first: today's plan with Start buttons and the week on the left, and each subject with a "
        "progress ring, its level and what comes next on the right.",
        "Progress shows the headline numbers, then progress by strand (Biology, Reading, Number ...), then every "
        "objective; Bloom's levels can be shown when needed. Exports are under one Export button.",
        "Evidence to check: the list on the left, the question and answer on the right, and a clear decision panel. "
        "Empty lists now say so.",
        "Switch between real and demo data, and between This computer only, Studio and Student, from the button at "
        "the bottom left of the sidebar.",
    ],
    "0.6.3": [
        "Choosing what to learn now goes one level at a time: first only the strands (for example Biology, "
        "Chemistry, Physics, Earth and space). Click Biology and the view slides over to Biology - its heading, "
        "coverage and level at the top and only its chapters below. Click a chapter and only its objectives appear.",
        "A trail at the top (Science > Biology > Life processes) shows where you are; click any part of it, or Back, "
        "to go up again - the view slides back the other way.",
        "Suggestions at the top, and objectives chosen from the list, open straight at their chapter.",
    ],
    "0.6.2": [
        "Choosing what to learn is now done with cards: pick the subject, then a strand (Science: Biology, Chemistry, "
        "Physics, Earth and space ...; English: Reading, Writing; Maths: Number, Algebra, Geometry and measure, "
        "Statistics and probability), then a chapter, then the objective.",
        "Every card shows how much is covered and the level you are at (Not started, Getting started, Developing, "
        "Secure, Mastered), with a coloured bar, mastered and to-review counts, revision due and a star where the "
        "app suggests going next. Choosing a card sets the right kind of session for it.",
        "The three best suggestions are still one click away at the top.",
    ],
    "0.6.1": [
        "Studio, hands-free: after you import files the AI queue opens by itself. Paste the prompt into a new chat, and "
        "when the AI replies just press its Copy button - the answer is stored at once and the next prompt is already "
        "on the clipboard. Stop whenever you like: every stored part is saved and the queue continues next time.",
        "Google Drive updates by itself on the Studio: when you close the AI queue and when you close the app, any "
        "new work is published as the next content pack (Settings > Shared content - can be turned off).",
        "Install an earlier content version: go back to any published pack (Settings > Shared content). Learning "
        "records are kept and old packs are never deleted. On the Studio you can publish it again as the newest, so "
        "student computers go back too.",
        "Fixed: pressing 'Paste AI answer & store' while the prompt was still on the clipboard stored the prompt's "
        "example as questions. That is now refused, and any such entries are rejected automatically.",
    ],
    "0.6.0": [
        "Shared content: keep one master copy of your books, questions, mark schemes and curriculum in a Google Drive "
        "folder. Settings > Shared content: set your main computer to Studio and a student's computer to Student.",
        "On the Studio, 'Publish content' puts the whole processed repository in the folder as a numbered content "
        "pack (originals are copied once). It refuses to overwrite newer content published from another computer.",
        "On a Student computer, 'New content' appears at the bottom right when a pack is ready. Installing makes a "
        "backup first, checks the pack, copies any new PDFs and keeps all learning records. Books and questions are "
        "read-only there - they are managed on the Studio.",
    ],
    "0.5.1": [
        "Much faster: the app no longer hangs when opening big lists. Learning objectives opened in seconds or even "
        "minutes with a full curriculum - it now takes a fraction of a second. Verification, Repository and the "
        "other tables are faster too.",
        "Verification shows the 200 most important items first (with the total waiting), so Approve and Reject "
        "respond straight away. The next ones move up as you work.",
        "Importing long books no longer freezes the window: files are read in the background with a 'please wait' "
        "box, and Windows no longer says 'Not responding'.",
        "If a screen ever takes longer than a second, the app notes it in its log file, so any slowness left can be "
        "traced.",
    ],
    "0.5.0": [
        "Revision planner: Home now shows 'This week' - what to do today, with a Start button for each item, and "
        "the rest of the week at a glance. It mixes new objectives with revision checks on the day they fall due, "
        "rotates the subjects, and keeps your rest day free.",
        "Start opens the session with the objective and the right session type already chosen.",
        "The plan is worked out fresh from your results each time, so it adapts as you go. Choose how many sessions "
        "a day (1-4) or turn it off in Settings > Revision planner. Nothing new is stored in your data.",
    ],
    "0.4.0": [
        "Add many books and tests at once: choose several files with 'Import files...' or drag them onto the "
        "Repository page. One form lists every file with its title (from the file name) and guessed subject, role, "
        "type and year - check them and import them all together.",
        "Process with AI: a queue that works through every part waiting for the AI. The app splits long books into "
        "parts that fit one chat, and for each part you just press 'Copy prompt & open AI', then 'Paste AI answer & "
        "store' - the next part opens by itself. It remembers what's done, so you can stop and continue later.",
        "Sources you processed by hand before are recognised and not asked again. For PDFs, the original pages of "
        "each part can be attached so the AI sees diagrams and scans.",
    ],
    "0.3.2": [
        "Original pages for the AI: when a session uses questions from your uploaded PDFs, the app now makes a small "
        "PDF of exactly those pages (with their diagrams, graphs and tables). Drag it into the AI chat with the "
        "prompt - 'Show file' opens the folder with it selected. The prompt tells the tutor to expect it.",
        "This fixes questions that depend on a figure: until now the tutor only received the extracted text. You can "
        "turn it off with 'Attach original pages' on the Prompt step. Word, PowerPoint and Excel sources are listed "
        "so you can attach them whole if needed.",
    ],
    "0.3.1": [
        "Repository as cards: each book, test or worksheet is a card showing its subject, type, edition, how much "
        "text was found, its verification status and how many items it holds. A Cards / List switch keeps the "
        "table view available.",
        "Tidier Repository actions: Import file, Items, Extraction prompt and Paste AI proposals are the main "
        "buttons; everything else (revisions, notes, verification, archive, delete) is under 'More actions'.",
        "Easier-to-read tables everywhere: more spacing, statuses and scores shown as coloured badges (green 80% "
        "and above, amber 60-79%, red below 60%), and 'n/a' / 'Not assessed' faded so real results stand out. "
        "Long text is no longer cut off.",
    ],
    "0.3.0": [
        "Simpler menu: 6 entries instead of 13 - Home, Learn, Progress, Review, Library and Settings. Related pages "
        "are tabs at the top (for example Library has Repository, Curriculum and Improvement log).",
        "One Review place: Evidence, Report issues and Verification are tabs on a single Review page. The menu and "
        "each tab show how many items are waiting, and Review opens on the first tab that needs attention.",
        "Faster hand-off to the AI: 'Copy prompt & open ChatGPT/Claude/Gemini' copies the prompt, opens the website "
        "and moves straight to the report step.",
        "Paste report & check: copy the tutor's report in the chat, press one button, and it is pasted and checked "
        "at once. When you come back to the app with the report already copied, the app offers to paste it.",
        "Clearer Home: each subject shows how much of the curriculum is started, a coloured bar (mastered, "
        "provisional, learning, needs review, not started), and the next objective in words. One 'Open Review' "
        "button appears only when something is waiting.",
    ],
    "0.2.2": [
        "Automatic updates: the app checks for a new version once a day (Settings > About this version > Check "
        "for updates now, any time). It shows what's new and you choose when to install. Your data is backed up "
        "first, the update installs by itself, and the app reopens.",
        "Updates never touch your data folder - learning records, repositories, sessions, backups and settings "
        "are kept exactly where they are.",
    ],
    "0.2.1": [
        "Fixed: the app could hang or freeze when closing. Closing now saves and closes the data, then exits "
        "straight away; it no longer waits if another program has a data file open, and an error during closing "
        "is written to the log instead of opening a hidden message box.",
        "The app can only be opened once at a time; starting it again shows that it is already open.",
        "Each close is recorded step by step in the log (logs\\app.log) to help diagnose any future problem.",
    ],
    "0.2.0": [
        "Repository: 'Delete permanently' removes an incorrect or accidental upload and all its data, after a "
        "confirmation. Archive (retire) and Deactivate (exclude) still work as before, and archived or deactivated "
        "sources can now be reactivated.",
        "Sessions: 'End session - upload report later' ends a session without its report. Upload the missing report "
        "later from Home or Session history; it is attached only to the session it names.",
        "Upgrades install over the existing version. Data, settings and history are kept, and a backup is made "
        "automatically before the database is updated.",
    ],
    "0.1.0": ["First release."],
}

PROMPT_TEMPLATE_VERSION = "prompt-templates/2"
REPORT_SCHEMA_VERSION = "s9-report/1"
PARSER_VERSION = "report-parser/1"
MASTERY_RULE_VERSION = "mastery-rule/1"
EXTRACTOR_VERSION = "extractor/1"

# Decision 173A: one Cambridge curriculum edition is hard-coded into the app.
# The objective wording itself must be loaded from the official framework
# (never invented); this constant fixes WHICH edition the app accepts.
CURRICULUM_EDITION = {
    "edition_key": "CAMB-LS-STAGE9-2020",
    "title": "Cambridge Lower Secondary curriculum frameworks - Stage 9",
    "version_label": "Frameworks for first teaching from 2021 (Mathematics 0862, English 0861, Science 0893)",
}

SUBJECTS = [
    # code, name, Cambridge curriculum code
    ("MATH", "Mathematics", "0862"),
    ("ENG", "English", "0861"),
    ("SCI", "Science", "0893"),
]
SUBJECT_NAMES = {c: n for c, n, _ in SUBJECTS}

PROVIDERS = {
    "chatgpt": {"name": "ChatGPT", "url": "https://chatgpt.com/"},
    "claude": {"name": "Claude", "url": "https://claude.ai/new"},
    "gemini": {"name": "Gemini", "url": "https://gemini.google.com/app"},
}

DEFAULT_SETTINGS: dict = {
    "display_name": "",
    "font_size": 11,
    "high_contrast": False,
    "date_format": "%d %b %Y",
    "datetime_format": "%d %b %Y %H:%M",
    # Grand design / master plan hypotheses: Claude for English, ChatGPT for
    # Mathematics, Gemini for Science. Configurable, not proven rankings.
    "providers": {"MATH": "chatgpt", "ENG": "claude", "SCI": "gemini"},
    "demo_mode": False,
    # v0.16.0: Premium (the tutor inside the app, paid with credits). Empty server = Premium off.
    "premium": {"server": ""},
    "updates": {
        "auto_check": True,
        "last_check": None,
        "last_error": None,
        "skipped": "",
    },
    "report_retry_limit": 3,
    "prompt_char_limit": 30000,
    "backup": {
        "auto_enabled": True,
        "external_dir": "",
        "retain_auto": 14,
        "last_success": None,
        "last_failure": None,
        "last_failure_reason": None,
    },
    "source_retention": "keep",  # keep | remove_after_extraction
    "source_hierarchy": [
        "official_framework",
        "official_mark_scheme",
        "past_paper",
        "scheme_of_work",
        "textbook",
        "workbook",
        "worksheet",
        "other",
    ],
    "planner": {"enabled": True, "sessions_per_day": 2},
    "wellbeing": {
        "enabled": True,
        "rest_day": 6,  # Monday=0 ... Sunday=6
        "curfew": "21:00",
        "break_minutes": 15,
    },
    "auto_approve": {  # Decision v1.7: default to human review until calibrated
        "curriculum_text": False,
        "lo_mapping": False,
        "question_extraction": False,
        "mark_scheme": False,
        "prerequisite": False,
    },
}


def default_root_for(app_id: str) -> Path:
    """The default data folder for a product id (CamJr / CamJrStudio; before release R: Stage9Tutor / Stage9Studio)."""
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / app_id
    return Path.home() / ".local" / "share" / app_id


def pointer_file_for(app_id: str) -> Path:
    """Small file in a fixed location that remembers the chosen data folder."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / app_id / "location.json"
    return Path.home() / ".config" / app_id / "location.json"


def _default_root() -> Path:
    return default_root_for(APP_ID)


def _pointer_file() -> Path:
    return pointer_file_for(APP_ID)


class DataLocationError(Exception):
    """Raised when the configured data folder is missing or unusable."""

    def __init__(self, path: Path, reason: str):
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


def default_data_dir() -> Path:
    return _default_root()


def configured_data_dir() -> tuple[Path, bool]:
    """Return (data_dir, explicitly_configured)."""
    env = os.environ.get("CAMJR_DATA_DIR") or os.environ.get("STAGE9_DATA_DIR")     # STAGE9_ = before release R
    if env:
        return Path(env), True
    pf = _pointer_file()
    if pf.exists():
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
            if data.get("data_dir"):
                return Path(data["data_dir"]), True
        except (OSError, ValueError):
            pass
    return default_data_dir(), False


def set_data_dir(path: Path) -> None:
    pf = _pointer_file()
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text(json.dumps({"data_dir": str(path)}), encoding="utf-8")


def check_writable(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise DataLocationError(path, f"The folder cannot be written to ({exc.strerror or exc}).")


class Paths:
    def __init__(self, root: Path):
        self.root = root

    @property
    def settings(self) -> Path:
        return self.root / "settings.json"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def backups(self) -> Path:
        return self.root / "backups"

    @property
    def sources(self) -> Path:
        return self.root / "sources"

    @property
    def exports(self) -> Path:
        return self.root / "exports"

    @property
    def preserved(self) -> Path:
        return self.root / "preserved"

    def db_file(self, name: str, demo: bool) -> Path:
        prefix = "demo_" if demo else ""
        return self.root / f"{prefix}{name}.db"

    def ensure(self) -> None:
        for p in (self.root, self.logs, self.backups, self.sources, self.exports, self.preserved):
            p.mkdir(parents=True, exist_ok=True)


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Settings:
    """JSON-backed settings with defaults. Writes are atomic."""

    def __init__(self, path: Path):
        self.path = path
        self.data = copy.deepcopy(DEFAULT_SETTINGS)
        if path.exists():
            try:
                self.data = _deep_merge(DEFAULT_SETTINGS, json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                # Keep the unreadable file for inspection rather than overwriting it.
                path.replace(path.with_suffix(".unreadable.json"))

    def get(self, key, default=None):
        return self.data.get(key, default)

    def __getitem__(self, key):
        return self.data[key]

    def set(self, key, value) -> None:
        self.data[key] = value
        self.save()

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.path)


def resource_path(rel: str) -> Path:
    """Locate bundled resources both in source checkouts and PyInstaller builds."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "app" / rel
    return Path(__file__).resolve().parent / rel
