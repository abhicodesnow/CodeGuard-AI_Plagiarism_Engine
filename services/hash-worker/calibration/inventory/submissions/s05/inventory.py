# CS102 Lab 4: inventory report
# Fill in the five functions marked TODO. Do not change main().

import sys


def parse_line(line: str):
    pieces = line.split()
    if len(pieces) != 3:
        return None
    name, quantity_text, price_text = pieces
    if not quantity_text.lstrip("-").isdigit():
        return None
    try:
        price = float(price_text)
    except ValueError:
        return None
    return name, int(quantity_text), price


def total_value(items: list) -> float:
    running = 0.0
    for item in items:
        name, quantity, price = item
        running = running + quantity * price
    return round(running, 2)


def most_valuable(items: list):
    if not items:
        return None
    values = [quantity * price for _, quantity, price in items]
    index = values.index(max(values))
    return items[index][0]


def low_stock(items: list, limit: int = 5) -> list:
    low = list(filter(lambda item: item[1] < limit, items))
    return [name for name, _, _ in low]


def by_value(items: list) -> list:
    decorated = [(-(q * p), name, (name, q, p)) for name, q, p in items]
    decorated.sort()
    return [entry for _, _, entry in decorated]


def main():
    items = []
    for line in sys.stdin:
        item = parse_line(line)
        if item is None:
            print(f"skipping: {line.strip()}", file=sys.stderr)
            continue
        items.append(item)
    if not items:
        print("no items")
        return
    print(f"total value: {total_value(items):.2f}")
    print(f"most valuable: {most_valuable(items)}")
    print("low stock:", ", ".join(low_stock(items)) or "none")
    for name, quantity, price in by_value(items):
        print(f"{name:<12}{quantity:>6}{quantity * price:>12.2f}")


if __name__ == "__main__":
    main()
