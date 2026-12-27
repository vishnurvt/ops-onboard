# Workflow guide

Every onboarding follows **Upload → Review setup → Results**, and every customer goes through the same import, validation and review rules under its own approved setup. This guide uses the included airport operations example, where the customers are airlines.

## Onboarding overview

**Onboarding overview**, at the top right, compares every airline: its status, how usable its first and latest files were, open errors and the time it took to become ready. Choose an airline to see its next actions and the main causes of its problems, then import a file for it directly.

## Upload

Select an existing airline or enter a new airline name. Browse a directory or drop a CSV/JSON file into the visible uploader. The preview identifies its filename, format, customer and record count. Optional fictional samples are under **Try an example instead**. **Previous imports & airline comparison** provides historical reports and a side-by-side comparison.

## Review setup

Match source columns to the shared model, using inline explanations and source examples. Open **Why these suggestions? / File profile** for ranked evidence and ambiguity warnings. Verify activity/status meanings and the timestamp policy in the same step. Unknown codes can remain **Report as unknown** and will produce diagnostics. Preview original versus converted values, then acknowledge the setup to enable **Save setup and import**.

Aliases and flight identifier rules are under advanced settings. The preview is pure normalization; database reference checks occur during import.

## Results

Counts describe the selected import's current outcomes. Expand an issue for confirmed evidence, hypothetical causes and a corrective action. Use record details to compare original and converted data. Upload related information and select **Retry waiting records** to recover missing dependencies across the airline.

Integration checks run automatically after import and recovery. The technical-review section explains current readiness and retains report history. Refresh checks after an advanced setup edit or exception review. Reviews cannot clear missing dependencies or repair rejected source data.

**Download results** produces a ZIP containing the selected import and source records, plus airline-wide accepted events, diagnostics, current setup, readiness and latest checks. Advanced sections provide activity charts, CSV export, YAML editing and configuration-version history.

## State and consistency

- One staged file carries through all three steps. Clear selected file discards the draft; explicitly choosing a sample replaces the staged source.
- Valid setup edits survive back navigation. Customer and file content are included in draft identity to isolate same-named files.
- New customer registration, approved setup, ingestion and certification share one transaction. Invalid documents cannot leave half-created customers.
- Unchanged setup reuses its version; stale concurrent edits require a fresh review.
- Original run counters remain historical. Current record outcomes describe later recovery or superseded attempts.

The [engineering notes](ENGINEERING.md) explain the rules behind these screens.
