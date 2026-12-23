#!/usr/bin/env python3

"""Analyse a vehicle fuel log exported from a spreadsheet."""

import argparse
import csv
import sys
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


LITRES_PER_IMPERIAL_GALLON = Decimal("4.54609")

# Mileage discrepancy thresholds.
TRIP_MINIMUM_DIFFERENCE = Decimal("10")
TRIP_PERCENTAGE_DIFFERENCE = Decimal("0.05")


@dataclass
class FuelEntry:
    date: date | None
    mileage: Decimal
    trip: Decimal | None
    fuel: Decimal
    price: Decimal | None
    fill_type: str
    csv_line: int
    purchase_info: bool = False


@dataclass
class Issue:
    level: str
    line: int
    message: str


def parse_number(value):
    """Parse a spreadsheet number, returning None for an empty value."""
    value = value.strip()

    if not value:
        return None

    value = value.replace(",", "").replace("£", "")

    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def parse_date(value):
    """Parse a UK-format spreadsheet date."""
    try:
        return datetime.strptime(value.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def find_header(rows):
    """Find the CSV header row and return its column mapping."""
    required = {"date", "mileage", "fuel (ltr)", "price", "type"}

    for index, row in enumerate(rows):
        headers = [value.strip().lower() for value in row]

        if required.issubset(set(headers)):
            columns = {}

            for name in required | {"trip", "discount", "forecourt", "notes"}:
                if name in headers:
                    columns[name] = headers.index(name)

            return index, columns

    raise ValueError(
        "Could not find a header row containing Date, Mileage, "
        "Fuel (ltr), Price and Type."
    )

def find_purchase_info_rows(rows, header_index, columns):
    """Identify likely vehicle-purchase entries containing only date and mileage."""

    def field(row, name):
        column = columns.get(name)

        if column is None or column >= len(row):
            return ""

        return row[column].strip()

    dated_rows = []
    mileage_rows = []
    candidates = []

    for index in range(header_index + 1, len(rows)):
        row = rows[index]

        if not any(value.strip() for value in row):
            continue

        entry_date = parse_date(field(row, "date"))
        mileage = parse_number(field(row, "mileage"))

        if entry_date is not None:
            dated_rows.append((index, entry_date))

        if mileage is not None:
            mileage_rows.append((index, mileage))

        if entry_date is not None and mileage is not None:
            candidates.append((index, entry_date, mileage))

    purchase_info_lines = set()

    input_fields = (
        "trip",
        "fuel (ltr)",
        "price",
        "discount",
        "forecourt",
        "type",
        "notes",
    )

    for index, entry_date, mileage in candidates:

        # Condition B: the immediately following CSV row must be blank.
        if index + 1 >= len(rows):
            continue

        if any(value.strip() for value in rows[index + 1]):
            continue

        # Condition C: no subsequent row may have a valid date.
        if any(
            row_index > index
            for row_index, _ in dated_rows
        ):
            continue

        # The entry must contain no other manually entered information.
        if any(field(rows[index], name) for name in input_fields):
            continue

        other_dates = [
            other_date
            for row_index, other_date in dated_rows
            if row_index != index
        ]

        other_mileages = [
            other_mileage
            for row_index, other_mileage in mileage_rows
            if row_index != index
        ]

        if not other_dates or not other_mileages:
            continue

        # Condition A: date earlier than at least 90% of other dates.
        later_dates = sum(
            other_date > entry_date
            for other_date in other_dates
        )

        if later_dates * 10 < len(other_dates) * 9:
            continue

        # Condition A: mileage lower than at least 90% of other mileages.
        higher_mileages = sum(
            other_mileage > mileage
            for other_mileage in other_mileages
        )

        if higher_mileages * 10 < len(other_mileages) * 9:
            continue

        purchase_info_lines.add(index + 1)

    return purchase_info_lines

def load_csv(filename):
    """Load and validate the basic structure of the CSV."""
    entries = []
    issues = []

    with open(filename, newline="", encoding="utf-8-sig") as csv_file:
        rows = list(csv.reader(csv_file))

    header_index, columns = find_header(rows)
    purchase_info_lines = find_purchase_info_rows(rows, header_index, columns, )

    for index in range(header_index + 1, len(rows)):
        row = rows[index]
        line = index + 1

        if not any(value.strip() for value in row):
            continue

        def field(name):
            column = columns.get(name)

            if column is None or column >= len(row):
                return ""

            return row[column].strip()

        entry_date = parse_date(field("date"))
        mileage = parse_number(field("mileage"))
        trip = parse_number(field("trip"))
        fuel = parse_number(field("fuel (ltr)"))
        price = parse_number(field("price"))
        fill_type = field("type").upper()

        invalid = False

        if line in purchase_info_lines:
            entries.append(
                FuelEntry(date=entry_date, mileage=mileage, trip=None, fuel=Decimal("0"), price=None, fill_type="", csv_line=line, purchase_info=True, )
            )
            continue

        if entry_date is None:
            issues.append(Issue("ERROR", line, "Missing or invalid date."))

        if mileage is None:
            issues.append(Issue("ERROR", line, "Missing or invalid mileage."))
            invalid = True

        if fuel is None:
            issues.append(
                Issue("ERROR", line, "Missing or invalid fuel quantity.")
            )
            invalid = True
        elif fuel <= 0:
            issues.append(Issue("ERROR", line, "Fuel quantity must be positive."))
            invalid = True

        if fill_type not in ("F", "P"):
            issues.append(
                Issue("ERROR", line, "Missing or invalid fill type; expected F or P.")
            )
            invalid = True

        if price is None:
            issues.append(
                Issue("WARNING", line, "Missing or invalid fuel price.")
            )
        elif price <= 0:
            issues.append(
                Issue("WARNING", line, "Fuel price is not positive.")
            )

        if trip is None:
            issues.append(
                Issue("WARNING", line, "Missing or invalid trip-meter reading.")
            )
        elif trip < 0:
            issues.append(
                Issue("WARNING", line, "Negative trip-meter reading.")
            )

        if invalid:
            continue

        entries.append(
            FuelEntry(
                date=entry_date,
                mileage=mileage,
                trip=trip if trip is not None and trip >= 0 else None,
                fuel=fuel,
                price=price if price is not None and price > 0 else None,
                fill_type=fill_type,
                csv_line=line,
            )
        )

    if not any(not entry.purchase_info for entry in entries):
        raise ValueError("No usable fuel entries were found.")
    
    return entries, issues

def validate_entries(entries, issues):
    """Check spreadsheet chronology, odometer and trip-meter consistency."""

    # The spreadsheet is newest first. Reverse the CSV row order
    # to process entries chronologically, from oldest to newest.
    ordered = sorted(
        entries,
        key=lambda entry: entry.csv_line,
        reverse=True,
    )

    seen = set()

    for entry in ordered:
        if entry.date is not None:
            key = (entry.date, entry.mileage)

            if key in seen:
                issues.append(
                    Issue(
                        "WARNING",
                        entry.csv_line,
                        "Duplicate date and mileage reading.",
                    )
                )

            seen.add(key)

    for older, newer in zip(ordered, ordered[1:]):

        # The date should not go backwards as we move forward
        # through the spreadsheet's chronology.
        if (
            older.date is not None
            and newer.date is not None
            and newer.date < older.date
        ):
            issues.append(
                Issue(
                    "ERROR",
                    newer.csv_line,
                    f"Date-order conflict with CSV line {older.csv_line}: "
                    f"newer entry is dated {newer.date:%d/%m/%Y}, "
                    f"but older entry is dated {older.date:%d/%m/%Y}.",
                )
            )

        distance = newer.mileage - older.mileage

        if distance < 0:
            issues.append(
                Issue(
                    "ERROR",
                    newer.csv_line,
                    f"Odometer decreased in spreadsheet order from "
                    f"{older.mileage} to {newer.mileage}.",
                )
            )
            continue

        if distance == 0:
            issues.append(
                Issue(
                    "WARNING",
                    newer.csv_line,
                    "No mileage increase since previous entry.",
                )
            )

        if newer.trip is not None and distance > 0:
            difference = abs(distance - newer.trip)
            tolerance = max(
                TRIP_MINIMUM_DIFFERENCE,
                distance * TRIP_PERCENTAGE_DIFFERENCE,
            )

            if difference > tolerance:
                issues.append(
                    Issue(
                        "WARNING",
                        newer.csv_line,
                        f"Trip-meter discrepancy: odometer advanced "
                        f"{distance} miles, trip meter reports "
                        f"{newer.trip} miles.",
                    )
                )

    return ordered


def check_full_to_full(entries, issues):
    """Identify completed full-to-full MPG measurement intervals."""
    previous_full = None
    pending_entries = []
    intervals = []

    for entry in entries:
        if entry.purchase_info:
            continue

        if previous_full is None:
            if entry.fill_type == "F":
                previous_full = entry

            continue

        pending_entries.append(entry)

        if entry.fill_type == "F":
            distance = entry.mileage - previous_full.mileage

            litres = sum(
                (item.fuel for item in pending_entries),
                Decimal("0"),
            )

            if distance > 0 and litres > 0:
                mpg = distance * LITRES_PER_IMPERIAL_GALLON / litres

                intervals.append(
                    (previous_full, entry, distance, litres, mpg)
                )

            previous_full = entry
            pending_entries = []

    return intervals

def annual_statistics(entries):
    """Calculate annual statistics using calendar-year boundaries."""

    dated_entries = [
        entry for entry in entries
        if entry.date is not None
    ]

    years = sorted({
        entry.date.year
        for entry in dated_entries
        if not entry.purchase_info
    })
    
    results = []

    for year in years:
        year_entries = [
            entry for entry in dated_entries
            if entry.date.year == year
        ]

        fuel_entries = [
            entry for entry in year_entries
            if not entry.purchase_info
        ]

        year_start = date(year, 1, 1)

        before_year = [
            entry for entry in dated_entries
            if entry.date < year_start
        ]

        # Entries are in chronological order.
        initial = before_year[-1] if before_year else None
        final = year_entries[-1] if year_entries else None

        litres = sum(
            (entry.fuel for entry in fuel_entries),
            Decimal("0"),
        )

        prices = [
            entry.price for entry in fuel_entries
            if entry.price is not None
        ]

        cost = sum(prices, Decimal("0"))

        distance = None
        mpg = None

        if initial is not None and final is not None:
            distance = final.mileage - initial.mileage

            if distance > 0 and litres > 0:
                mpg = (
                    distance * LITRES_PER_IMPERIAL_GALLON / litres
                )

        results.append(
            {
                "year": year,
                "initial": initial,
                "final": final,
                "distance": distance,
                "litres": litres,
                "cost": cost,
                "mpg": mpg,
                "entries": fuel_entries,
                "missing_prices": len(fuel_entries) - len(prices),
            }
        )

    return results

def formula_sum(sheet, column, entries):
    """Generate a spreadsheet SUM formula for the relevant rows."""
    row_numbers = sorted(entry.csv_line for entry in entries)

    if not row_numbers:
        return "=0"

    # Combine adjacent rows into ranges.
    ranges = []
    start = previous = row_numbers[0]

    for row in row_numbers[1:]:
        if row == previous + 1:
            previous = row
        else:
            ranges.append((start, previous))
            start = previous = row

    ranges.append((start, previous))

    references = []

    for start, end in ranges:
        if start == end:
            references.append(f"{sheet}.{column}{start}")
        else:
            references.append(
                f"{sheet}.{column}{start}:{sheet}.{column}{end}"
            )

    return f"=SUM({','.join(references)})"


def print_report(entries, issues, results, intervals, show_formulae, show_mpg, sheet):
    """Print the analysis report."""
    errors = [issue for issue in issues if issue.level == "ERROR"]
    warnings = [issue for issue in issues if issue.level == "WARNING"]

    print()
    print("FUEL LOG VALIDATION")
    print("===================")
    print(f"Usable entries: {len(entries)}")
    print(f"Errors:         {len(errors)}")
    print(f"Warnings:       {len(warnings)}")

    for level, title in (
        ("ERROR", "ERRORS"),
        ("WARNING", "WARNINGS"),
    ):
        selected = [issue for issue in issues if issue.level == level]

        if selected:
            print()
            print(title)
            print("-" * len(title))

            for issue in selected:
                entry = next(
                    (item for item in entries if item.csv_line == issue.line),
                    None,
                )

                date_text = (
                    entry.date.strftime("%d/%m/%Y")
                    if entry and entry.date is not None
                    else "Unknown date"
                )

                print(
                    f"CSV line {issue.line} ({date_text}): "
                    f"{issue.message}"
                )

    if show_mpg:
        print()
        print("FULL-TO-FULL MPG INTERVALS")
        print("==========================")

        if not intervals:
            print("No completed full-to-full intervals found.")
        else:
            print(
                f"{'From':<12} {'To':<12} {'Distance':>10} "
                f"{'Fuel (L)':>12} {'MPG':>8}"
            )

            for start, end, distance, litres, mpg in intervals:
                start_date = (
                    start.date.strftime("%d/%m/%Y")
                    if start.date is not None else "Unknown"
                )
                end_date = (
                    end.date.strftime("%d/%m/%Y")
                    if end.date is not None else "Unknown"
                )

                print(
                    f"{start_date:<12}  "
                    f"{end_date:<12}  "
                    f"{distance:>10.1f} "
                    f"{litres:>12.2f} "
                    f"{mpg:>8.2f}"
                )

    print()
    print("ANNUAL STATISTICS")
    print("=================")

    print(
        f"{'Year':<6} {'Initial':>10} {'Final':>10} "
        f"{'Distance':>10} {'Fuel (L)':>11} "
        f"{'Cost':>11} {'MPG':>8}"
    )

    for result in results:
        initial = result["initial"]
        final = result["final"]

        initial_value = f"{initial.mileage:.0f}" if initial else "-"
        final_value = f"{final.mileage:.0f}" if final else "-"

        distance = (
            f"{result['distance']:.0f}"
            if result["distance"] is not None else "-"
        )

        mpg = (
            f"{result['mpg']:.2f}"
            if result["mpg"] is not None else "-"
        )

        print(
            f"{result['year']:<6} "
            f"{initial_value:>10} "
            f"{final_value:>10} "
            f"{distance:>10} "
            f"{result['litres']:>11.2f} "
            f"£{result['cost']:>10.2f} "
            f"{mpg:>8}"
        )

        if final is not None and final.fill_type == "P":
            print(
                f"  WARNING: {result['year']} ends with a partial fill (P). "
                "Annual MPG may be affected by the difference in tank contents."
            )

        if initial is not None and initial.fill_type == "P":
            print(
                f"  WARNING: {result['year']} starts from a partial fill (P). "
                "Annual MPG may be affected by the difference in tank contents."
            )

        if result["missing_prices"]:
            print(
                f"  WARNING: {result['missing_prices']} purchase(s) "
                "have no usable price; annual expenditure is incomplete."
            )

        if initial is None:
            print(
                f"  WARNING: No mileage reading before {result['year']}; "
                "annual distance cannot be calculated."
            )

    if show_formulae:
        print()
        print("ANNUAL SPREADSHEET FORMULAE")
        print("===========================")

        for result in results:
            initial = result["initial"]
            final = result["final"]
            year = result["year"]
            year_entries = result["entries"]

            print()
            print(year)
            print("-" * len(str(year)))

            if initial is not None:
                print(
                    f"Initial mileage:       ={sheet}.B{initial.csv_line}"
                )

            if final is not None:
                print(
                    f"Final mileage:         ={sheet}.B{final.csv_line}"
                )

            if initial is not None and final is not None:
                print(
                    f"Distance:              ="
                    f"{sheet}.B{final.csv_line}-{sheet}.B{initial.csv_line}"
                )

            print(
                "Fuel expenditure:      "
                + formula_sum(sheet, "H", year_entries)
            )

            print(
                "Fuel consumption:      "
                + formula_sum(sheet, "F", year_entries)
            )

            if initial is not None and final is not None:
                fuel_formula = formula_sum(sheet, "F", year_entries)

                print(
                    f"MPG:                   ="
                    f"({sheet}.B{final.csv_line}-"
                    f"{sheet}.B{initial.csv_line})*"
                    f"{LITRES_PER_IMPERIAL_GALLON}/"
                    f"({fuel_formula[1:]})"
                )


def main():
    parser = argparse.ArgumentParser(
        description="Analyse a vehicle fuel-log CSV file."
    )

    parser.add_argument(
        "filename",
        type=Path,
        help="CSV file exported from the vehicle fuel spreadsheet",
    )

    parser.add_argument(
        "--show-formulae",
        action="store_true",
        help="Show spreadsheet formulas for annual statistics",
    )

    parser.add_argument(
        "--show-mpg",
        action="store_true",
        help="Show individual full-to-full MPG intervals",
    )

    parser.add_argument(
        "--sheet-name",
        default="Fuel",
        help="Spreadsheet worksheet name (default: Fuel)",
    )

    args = parser.parse_args()

    if not args.filename.is_file():
        parser.error(f"File not found: {args.filename}")

    try:
        entries, issues = load_csv(args.filename)
        entries = validate_entries(entries, issues)

        intervals = check_full_to_full(entries, issues)
        results = annual_statistics(entries)

        print_report(
            entries,
            issues,
            results,
            intervals,
            args.show_formulae,
            args.show_mpg,
            args.sheet_name,
        )

        return 1 if any(issue.level == "ERROR" for issue in issues) else 0

    except (OSError, ValueError, csv.Error) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
