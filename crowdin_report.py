#!/usr/bin/env python3
"""Crowdin project activity report generator.

The script talks to the Crowdin API v2 and prints:
  - Overall project metadata.
  - Languages ranked by translation progress including top contributors.
  - Active contributors in the last N days and contributors that have gone quiet.
  - Languages with zero activity highlighted as inactive.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import typing as t
from collections.abc import Sequence

from dotenv import load_dotenv

from crowdin_client import CrowdinAPIError, CrowdinClient
from crowdin_preflight import PreflightCheckError, run_preflight_checks


def parse_iso_timestamp(value: t.Optional[str]) -> t.Optional[dt.datetime]:
    if not value:
        return None

    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        parsed = dt.datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except ValueError:
        return None


def pick_numeric(*candidates: t.Optional[t.Union[int, float]]) -> float:
    """Return the first candidate that is not None."""
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            return float(candidate)
        except (TypeError, ValueError):
            continue
    return 0.0


def collect_report(
    project: t.Dict[str, t.Any],
    languages: t.List[t.Dict[str, t.Any]],
    contributors: t.List[t.Dict[str, t.Any]],
    top_members: t.Optional[t.Sequence[t.Dict[str, t.Any]]],
    active_days: int,
) -> t.Dict[str, t.Any]:
    now = dt.datetime.now(dt.timezone.utc)
    active_delta = dt.timedelta(days=active_days)

    lang_stats: t.Dict[str, t.Dict[str, t.Any]] = {}
    for lang in languages:
        lang_id = lang.get("id") or lang.get("languageId")
        if not lang_id:
            continue
        lang_stats[lang_id] = {
            "id": lang_id,
            "name": lang.get("name"),
            "twoLettersCode": lang.get("twoLettersCode"),
            "threeLettersCode": lang.get("threeLettersCode"),
            "locale": lang.get("locale"),
            "translationProgress": float(lang.get("translationProgress") or 0.0),
            "approvalProgress": float(lang.get("approvalProgress") or 0.0),
            "wordsToDo": pick_numeric(lang.get("wordsToDo")),
            "wordsTranslated": pick_numeric(
                lang.get("wordsTranslated"),
                lang.get("translated"),
            ),
            "wordsApproved": pick_numeric(
                lang.get("wordsApproved"),
                lang.get("approved"),
            ),
            "contributors": [],
        }

    language_top_translators: t.Dict[str, t.Dict[str, t.Any]] = {}
    approval_totals: t.Dict[str, t.Dict[str, t.Any]] = {}

    def ensure_language_record(language_id: str) -> t.Dict[str, t.Any]:
        if language_id not in lang_stats:
            lang_stats[language_id] = {
                "id": language_id,
                "name": language_id,
                "translationProgress": 0.0,
                "approvalProgress": 0.0,
                "wordsToDo": 0.0,
                "wordsTranslated": 0.0,
                "wordsApproved": 0.0,
                "contributors": [],
            }
        return lang_stats[language_id]

    for member in top_members or []:
        user = member.get("user") or {}
        user_id = user.get("id") or user.get("username") or user.get("fullName")
        if not user_id:
            continue
        user_key = str(user_id)

        language_entries = member.get("languages") or member.get("details") or []
        if isinstance(language_entries, dict):
            language_entries = [language_entries]

        total_translated = 0.0
        total_approved = 0.0

        for lang_entry in language_entries or []:
            lang_id = (
                lang_entry.get("languageId")
                or (lang_entry.get("language") or {}).get("id")
                or lang_entry.get("id")
            )
            if not lang_id:
                continue
            words_bucket = lang_entry.get("words") or lang_entry
            translated = pick_numeric(
                lang_entry.get("translated"),
                lang_entry.get("translatedWords"),
                words_bucket.get("translated") if isinstance(words_bucket, dict) else None,
            )
            approved = pick_numeric(
                lang_entry.get("approved"),
                lang_entry.get("approvedWords"),
                words_bucket.get("approved") if isinstance(words_bucket, dict) else None,
            )
            total_translated += translated
            total_approved += approved

            lang_record = ensure_language_record(lang_id)
            lang_record.setdefault("reportContributors", []).append(
                {
                    "user": user,
                    "wordsTranslated": translated,
                    "wordsApproved": approved,
                }
            )
            current_top = language_top_translators.get(lang_id)
            if translated > 0 and (
                not current_top or translated > current_top.get("wordsTranslated", 0.0)
            ):
                language_top_translators[lang_id] = {
                    "user": user,
                    "wordsTranslated": translated,
                    "wordsApproved": approved,
                }

        if total_translated <= 0:
            continue

        candidate = approval_totals.get(user_key)
        if candidate:
            candidate["wordsTranslated"] += total_translated
            candidate["wordsApproved"] += total_approved
        else:
            approval_totals[user_key] = {
                "user": user,
                "wordsTranslated": total_translated,
                "wordsApproved": total_approved,
            }

    contributor_summaries: t.List[t.Dict[str, t.Any]] = []

    for contributor in contributors:
        user = {
            "id": contributor.get("id"),
            "username": contributor.get("username"),
            "fullName": contributor.get("fullName"),
        }
        last_activity = (
            parse_iso_timestamp(contributor.get("lastActivity"))
            or parse_iso_timestamp(contributor.get("lastSeen"))
        )
        languages_info = contributor.get("languages") or []
        total_words = 0.0
        language_entries: t.List[t.Dict[str, t.Any]] = []

        for lang_entry in languages_info:
            lang_id = lang_entry.get("languageId")
            if not lang_id:
                continue
            words_translated = pick_numeric(
                lang_entry.get("translated"),
                lang_entry.get("wordsTranslated"),
                lang_entry.get("translationProgress"),
            )
            approvals = pick_numeric(
                lang_entry.get("approved"),
                lang_entry.get("wordsApproved"),
                lang_entry.get("approvalProgress"),
            )
            total_words += words_translated

            if lang_id not in lang_stats:
                lang_stats[lang_id] = {
                    "id": lang_id,
                    "name": lang_entry.get("languageName", lang_id),
                    "translationProgress": 0.0,
                    "approvalProgress": 0.0,
                    "wordsToDo": 0.0,
                    "wordsTranslated": 0.0,
                    "wordsApproved": 0.0,
                    "contributors": [],
                }

            lang_stats[lang_id]["contributors"].append(
                {
                    "user": user,
                    "wordsTranslated": words_translated,
                    "wordsApproved": approvals,
                }
            )

            language_entries.append(
                {
                    "languageId": lang_id,
                    "wordsTranslated": words_translated,
                    "wordsApproved": approvals,
                }
            )

        contributor_summary = {
            "user": user,
            "totalWords": total_words,
            "languages": language_entries,
            "lastActivity": last_activity.isoformat()
            if last_activity
            else None,
            "isActive": bool(
                last_activity and now - last_activity <= active_delta
            ),
        }
        contributor_summaries.append(contributor_summary)

    for lang in lang_stats.values():
        contributors_for_lang = lang.get("contributors", [])
        report_contributors = lang.pop("reportContributors", [])
        if report_contributors:
            # Merge report-based contributors into the visible list.
            contributors_for_lang.extend(report_contributors)
        contributors_for_lang.sort(
            key=lambda item: item.get("wordsTranslated", 0.0), reverse=True
        )
        contributions_total = sum(
            item.get("wordsTranslated", 0.0) for item in contributors_for_lang
        )
        lang["totalWordsTranslated"] = max(
            contributions_total, lang.get("wordsTranslated", 0.0)
        )

    active_languages: t.List[str] = []
    inactive_languages: t.List[str] = []
    for lang_id, lang in lang_stats.items():
        has_activity = (
            lang.get("translationProgress", 0) > 0
            or lang.get("totalWordsTranslated", 0) > 0
        )
        if has_activity:
            active_languages.append(lang_id)
        else:
            inactive_languages.append(lang_id)

        if lang_id in language_top_translators:
            lang["topTranslator"] = language_top_translators[lang_id]

    contributor_summaries.sort(
        key=lambda entry: entry.get("totalWords", 0.0), reverse=True
    )

    high_approval: t.List[t.Dict[str, t.Any]] = []
    for candidate in approval_totals.values():
        translated = candidate.get("wordsTranslated", 0.0)
        approved = candidate.get("wordsApproved", 0.0)
        if translated <= 0:
            continue
        ratio = approved / translated if translated else 0.0
        candidate["approvalRatio"] = ratio
        if ratio >= 0.4:
            high_approval.append(candidate)

    high_approval.sort(
        key=lambda entry: entry.get("approvalRatio", 0.0), reverse=True
    )

    report = {
        "generatedAt": now.isoformat(),
        "project": {
            "id": project.get("id"),
            "name": project.get("name"),
            "targetLanguageIds": project.get("targetLanguageIds", []),
            "sourceLanguageId": project.get("sourceLanguageId"),
            "lastActivity": project.get("lastActivity"),
        },
        "languages": list(lang_stats.values()),
        "contributors": contributor_summaries,
        "activeLanguages": active_languages,
        "inactiveLanguages": inactive_languages,
        "highApprovalContributors": high_approval,
    }
    return report


def fetch_project_languages(
    client: CrowdinClient,
    project: t.Dict[str, t.Any],
    project_id: t.Union[str, int],
) -> t.List[t.Dict[str, t.Any]]:
    """Fetch project languages, falling back when the languages endpoint is unavailable."""
    try:
        return client.fetch_all(f"projects/{project_id}/languages")
    except CrowdinAPIError as exc:
        if exc.status_code != 404:
            raise
        print(
            "Warning: Unable to access project languages directly (404). "
            "Falling back to limited language metadata.",
            file=sys.stderr,
        )

    target_ids = project.get("targetLanguageIds") or []

    try:
        progress_entries = client.fetch_all(
            f"projects/{project_id}/languages/progress"
        )
    except CrowdinAPIError:
        progress_entries = []

    progress_by_id = {
        entry.get("languageId"): entry
        for entry in progress_entries
        if entry.get("languageId")
    }

    collected_ids: t.List[str] = []
    for lang_id in target_ids:
        if lang_id:
            collected_ids.append(lang_id)
    for lang_id in progress_by_id:
        if lang_id and lang_id not in collected_ids:
            collected_ids.append(lang_id)

    fallback_languages: t.List[t.Dict[str, t.Any]] = []
    for lang_id in collected_ids:
        progress = progress_by_id.get(lang_id, {})
        words_snapshot = progress.get("words") or {}

        translations_total = None
        try:
            translations_payload = client.get_json(
                f"projects/{project_id}/languages/{lang_id}/translations",
                params={"limit": 1, "offset": 0},
            )
            pagination = translations_payload.get("pagination") or {}
            translations_total = pagination.get("totalCount")
        except CrowdinAPIError as exc:
            print(
                f"Warning: Unable to list translations for language {lang_id}: {exc}",
                file=sys.stderr,
            )

        translated_words = pick_numeric(
            progress.get("translated"),
            progress.get("translatedWords"),
            words_snapshot.get("translated"),
            words_snapshot.get("done"),
        )
        approved_words = pick_numeric(
            progress.get("approved"),
            progress.get("approvedWords"),
            words_snapshot.get("approved"),
        )
        total_words = pick_numeric(
            progress.get("totalWords"),
            words_snapshot.get("total"),
        )
        words_to_do = 0.0
        if total_words and translated_words:
            words_to_do = max(total_words - translated_words, 0.0)
        elif total_words:
            words_to_do = max(total_words, 0.0)

        fallback_languages.append(
            {
                "id": lang_id,
                "languageId": lang_id,
                "name": progress.get("languageName")
                or lang_id,
                "twoLettersCode": progress.get("languageTwoLettersCode"),
                "threeLettersCode": progress.get("languageThreeLettersCode"),
                "locale": progress.get("languageLocale"),
                "translationProgress": pick_numeric(
                    progress.get("translationProgress"),
                    progress.get("translatedProgress"),
                    words_snapshot.get("translatedProgress"),
                ),
                "approvalProgress": pick_numeric(
                    progress.get("approvalProgress"),
                    progress.get("approvedProgress"),
                    words_snapshot.get("approvedProgress"),
                ),
                "translationsCount": pick_numeric(translations_total),
                "wordsToDo": words_to_do,
                "wordsTranslated": translated_words,
                "wordsApproved": approved_words,
                "contributors": [],
            }
        )

    if not fallback_languages:
        raise CrowdinAPIError(
            method="GET",
            path=f"projects/{project_id}/languages",
            status_code=404,
            detail="Languages could not be retrieved with fallback strategy.",
        )

    return fallback_languages


def fetch_top_members_report(
    client: CrowdinClient,
    project_id: t.Union[str, int],
    active_days: int,
) -> t.Sequence[t.Dict[str, t.Any]]:
    """Generate and download the top-members report in JSON format."""
    now = dt.datetime.now(dt.timezone.utc)
    schema: t.Dict[str, t.Any] = {
        "unit": "words",
        "format": "json",
    }
    if active_days > 0:
        date_to = now.date().isoformat()
        date_from = (now - dt.timedelta(days=active_days)).date().isoformat()
        schema["dateFrom"] = date_from
        schema["dateTo"] = date_to

    payload = client.generate_report(project_id, "top-members", schema)
    if isinstance(payload, dict):
        if "data" in payload and isinstance(payload["data"], list):
            return payload["data"]
        if "items" in payload and isinstance(payload["items"], list):
            return payload["items"]
    if isinstance(payload, list):
        return payload

    raise RuntimeError("Unexpected payload format returned by top-members report.")


def render_text_report(
    report: t.Dict[str, t.Any], top_contributors: int, active_days: int
) -> None:
    project = report["project"]
    languages: t.List[t.Dict[str, t.Any]] = report["languages"]
    contributors: t.List[t.Dict[str, t.Any]] = report["contributors"]

    print(
        f"Project: {project.get('name')} (ID: {project.get('id')}) | "
        f"Source language: {project.get('sourceLanguageId')} | "
        f"Targets: {len(project.get('targetLanguageIds', []))}"
    )

    last_activity = project.get("lastActivity")
    if last_activity:
        print(f"Last project activity: {last_activity}")
    print()

    print("Languages by activity:")
    languages_sorted = sorted(
        languages,
        key=lambda lang: (
            lang.get("translationProgress", 0.0),
            lang.get("totalWordsTranslated", 0.0),
        ),
        reverse=True,
    )
    for lang in languages_sorted:
        lang_id = lang.get("id")
        name = lang.get("name") or lang_id
        progress = lang.get("translationProgress", 0.0)
        approved = lang.get("approvalProgress", 0.0)
        translated_words = int(lang.get("totalWordsTranslated", 0.0))
        inactive_marker = " (inactive)" if lang_id in report["inactiveLanguages"] else ""
        print(
            f"  - {name} [{lang_id}]: {progress:.1f}% translated, "
            f"{approved:.1f}% approved, {translated_words} words by contributors"
            f"{inactive_marker}"
        )
        top = lang.get("contributors", [])[:top_contributors]
        if top:
            for entry in top:
                user = entry["user"]
                identity = user.get("username") or user.get("fullName") or f"User {user.get('id')}"
                print(
                    f"      · {identity}: "
                    f"{int(entry.get('wordsTranslated', 0))} words translated, "
                    f"{int(entry.get('wordsApproved', 0))} words approved"
                )
        top_translator = lang.get("topTranslator")
        if top_translator:
            user = top_translator["user"]
            identity = user.get("username") or user.get("fullName") or f"User {user.get('id')}"
            translated = int(top_translator.get("wordsTranslated", 0))
            approved = int(top_translator.get("wordsApproved", 0))
            print(
                f"      · Most translated (report): {identity} "
                f"({translated} words translated, {approved} approved)"
            )
    print()

    print(f"Active contributors (last {active_days} days):")
    active = [c for c in contributors if c.get("isActive")]
    if not active:
        print("  - None")
    else:
        for contributor in active:
            user = contributor["user"]
            identity = user.get("username") or user.get("fullName") or f"User {user.get('id')}"
            words = int(contributor.get("totalWords", 0))
            last = contributor.get("lastActivity") or "n/a"
            langs = ", ".join(
                f"{entry['languageId']} ({int(entry.get('wordsTranslated', 0))} words)"
                for entry in contributor.get("languages", [])
                if entry.get("wordsTranslated")
            )
            langs = langs or "no recent activity data"
            print(f"  - {identity}: {words} words | Last activity: {last} | {langs}")
    print()

    print("Inactive contributors:")
    inactive = [c for c in contributors if not c.get("isActive")]
    if not inactive:
        print("  - None")
    else:
        for contributor in inactive:
            user = contributor["user"]
            identity = user.get("username") or user.get("fullName") or f"User {user.get('id')}"
            words = int(contributor.get("totalWords", 0))
            last = contributor.get("lastActivity") or "n/a"
            print(f"  - {identity}: {words} words total | Last activity: {last}")

    if report["inactiveLanguages"]:
        print()
        print("Inactive languages (no recorded translation progress):")
        for lang_id in sorted(report["inactiveLanguages"]):
            print(f"  - {lang_id}")

    high_approval = report.get("highApprovalContributors") or []
    if high_approval:
        print()
        print("Contributors with approval ratio > 40% (report data):")
        for entry in high_approval:
            user = entry["user"]
            identity = user.get("username") or user.get("fullName") or f"User {user.get('id')}"
            translated = int(entry.get("wordsTranslated", 0))
            approved = int(entry.get("wordsApproved", 0))
            ratio = entry.get("approvalRatio", 0.0) * 100
            print(
                f"  - {identity}: {approved}/{translated} approved ({ratio:.1f}%)"
            )


def parse_args(argv: t.Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Crowdin project activity reporter")
    parser.add_argument(
        "--days",
        type=int,
        default=int(os.getenv("CROWDIN_ACTIVE_DAYS", "30")),
        help="Window (in days) to classify active contributors (default: 30)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=int(os.getenv("CROWDIN_TOP_CONTRIBUTORS", "5")),
        help="How many top contributors to list per language (default: 5)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the raw JSON payload instead of a textual summary",
    )
    parser.add_argument(
        "--project",
        type=str,
        default=os.getenv("CROWDIN_PROJECT_ID"),
        help="Override the project ID (defaults to CROWDIN_PROJECT_ID)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv or sys.argv[1:])

    token = os.getenv("CROWDIN_API_TOKEN") or os.getenv("CROWDIN_PERSONAL_TOKEN")
    project_id = args.project

    try:
        preflight = run_preflight_checks(token=token, project_id=project_id)
    except PreflightCheckError as exc:
        print(f"Preflight check failed: {exc}", file=sys.stderr)
        return 1

    token = preflight["token"]
    project_id = preflight["project_id"]
    project = preflight["project"]
    base_url = preflight["base_url"]

    try:
        with CrowdinClient(token=token, base_url=base_url) as client:
            languages = fetch_project_languages(client, project, project_id)
            contributors: t.List[t.Dict[str, t.Any]] = []
            try:
                top_members = fetch_top_members_report(
                    client, project_id, active_days=args.days
                )
            except (CrowdinAPIError, RuntimeError) as exc:
                print(
                    f"Warning: Unable to fetch top-members report: {exc}",
                    file=sys.stderr,
                )
                top_members = []
    except CrowdinAPIError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    report = collect_report(
        project=project,
        languages=languages,
        contributors=contributors,
        top_members=top_members,
        active_days=args.days,
    )

    if args.json:
        json.dump(report, sys.stdout, indent=2)
        print()
    else:
        render_text_report(
            report=report, top_contributors=args.top, active_days=args.days
        )

    return 0


def app_main() -> int:
    """Entry point used by uv / console scripts."""
    return main()


if __name__ == "__main__":
    sys.exit(app_main())
