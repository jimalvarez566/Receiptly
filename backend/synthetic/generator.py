"""A year of expense receipts for a made-up business, with planted fraud.

Deterministic: the same seed and ``now`` give the same receipts. Pure data;
``seed_synthetic_business.py`` writes it to the database and runs the real
fraud pipeline over it, in submission order.

Seven employees with department-shaped habits (sales travels and takes
clients to dinner, engineering buys equipment, operations pays for parking
and fuel), seasonal volume, and receipt text written the way OCR reads a
printed receipt, so the categorizer and duplicate checks work on it as they
would on a photo.

Every receipt is labelled "legit" or with the fraud scheme it was planted as.
Schemes follow the ACFE's expense-reimbursement categories (``SCHEMES``):

* multiple reimbursement — the same receipt claimed again later
  (``resubmission``) or by a colleague (``shared_claim``);
* overstated expense — a total edited upward (``inflated_total``), one bill
  split into two checks under the meal limit (``split_purchase``), meals kept
  just under the limit (``threshold_hugging``), a month of equipment far
  beyond the employee's norm (``spend_spike``);
* mischaracterized expense — personal purchases (``personal_expense``) and
  late-night bar tabs (``after_hours``).

Fictitious receipts (fabricated or template-made) aren't simulated: telling
them apart is a question about the image, which this data doesn't model.
"""

import math
import random
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")

SCHEMES = {
    "resubmission": "multiple_reimbursement",
    "shared_claim": "multiple_reimbursement",
    "inflated_total": "overstated",
    "split_purchase": "overstated",
    "threshold_hugging": "overstated",
    "spend_spike": "overstated",
    "personal_expense": "mischaracterized",
    "after_hours": "mischaracterized",
}

# Planted per year; scaled down (at least one each) for shorter spans.
# split_purchase counts pairs.
_FRAUD_PER_YEAR = {
    "resubmission": 6, "shared_claim": 3, "inflated_total": 5, "split_purchase": 4,
    "threshold_hugging": 6, "spend_spike": 6, "personal_expense": 8, "after_hours": 4,
}

# Relative volume by calendar month: summer lull, spring and fall conferences,
# December client dinners.
_SEASON = {1: 0.9, 2: 1.0, 3: 1.15, 4: 1.0, 5: 1.0, 6: 0.95,
           7: 0.8, 8: 0.8, 9: 1.1, 10: 1.05, 11: 1.0, 12: 1.2}


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)


@dataclass(frozen=True)
class Person:
    key: str
    name: str
    department: str
    card: str                    # last four digits of their company card
    rates: dict[str, float]      # event kind -> expected number per month

    @property
    def email(self) -> str:
        first, last = self.name.lower().split(" ", 1)
        return f"{first}.{last.replace(' ', '')}@example.com"


PEOPLE: tuple[Person, ...] = (
    Person("maria", "Maria Lopez", "Sales", "4821",
           {"trip": 0.6, "client_meal": 0.8, "meal": 1.5, "coffee": 1.0, "ride": 0.4}),
    Person("james", "James Carter", "Sales", "7710",
           {"trip": 0.5, "client_meal": 0.6, "meal": 1.5, "coffee": 0.8, "fuel": 0.6, "ride": 0.3}),
    Person("priya", "Priya Natarajan", "Executive", "3094",
           {"trip": 0.4, "client_meal": 1.0, "meal": 0.8, "coffee": 0.6}),
    Person("tom", "Tom Becker", "Engineering", "5562",
           {"trip": 0.08, "meal": 0.6, "coffee": 0.6, "supplies": 0.4, "electronics": 0.3}),
    Person("aisha", "Aisha Mohammed", "Engineering", "6203",
           {"trip": 0.1, "meal": 0.6, "coffee": 0.5, "supplies": 0.4, "electronics": 0.25}),
    Person("lena", "Lena Kowalski", "Marketing", "1187",
           {"trip": 0.2, "client_meal": 0.3, "meal": 1.2, "coffee": 0.8, "printing": 0.6}),
    Person("diego", "Diego Ramirez", "Operations", "9035",
           {"supplies": 1.4, "parking": 1.2, "fuel": 0.8, "meal": 0.6}),
)


@dataclass
class SyntheticReceipt:
    person: str                  # Person.key
    merchant: str                # the name OCR would pick
    kind: str                    # restaurant, coffee, hotel, ...
    amount: Decimal              # the printed total
    transaction_date: date
    transaction_time: str        # as printed
    submitted_at: datetime
    line_items: list[dict]
    raw_text: str
    label: str = "legit"
    copy_of: "SyntheticReceipt | None" = field(default=None, repr=False)
    photo: int = 0               # 0: first photo; 1+: another photo of the same paper

    @property
    def scheme_group(self) -> str | None:
        return SCHEMES.get(self.label)


# ---------------------------------------------------------------------------
# Places
# ---------------------------------------------------------------------------

_HOME = ("Irvine, CA 92614", "Tax", Decimal("0.0775"))
_CITIES = [
    ("Chicago", "Chicago, IL 60601", "ORD", Decimal("0.1025")),
    ("Austin", "Austin, TX 78701", "AUS", Decimal("0.0825")),
    ("Seattle", "Seattle, WA 98101", "SEA", Decimal("0.1035")),
    ("Denver", "Denver, CO 80202", "DEN", Decimal("0.0881")),
    ("Boston", "Boston, MA 02110", "BOS", Decimal("0.0700")),
    ("Atlanta", "Atlanta, GA 30303", "ATL", Decimal("0.0890")),
]
_STREETS = ["Main St", "Market St", "Park Ave", "Broadway", "Oak St", "Lake Shore Dr",
            "Congress Ave", "Pine St", "Peachtree St", "Harbor Blvd", "Spectrum Center Dr"]
_SERVERS = ["Kai", "Ana", "Marcus", "Jo", "Sam", "Rosa", "Devin", "Mia", "Theo", "Nina"]
_DRIVERS = ["Ahmed", "Carlos", "Linh", "Grace", "Omar", "Beth", "Ravi", "Tasha"]

# name, cuisine, sit-down
_RESTAURANTS = [
    ("Olive Garden", "italian", True), ("Nonna's Trattoria", "italian", True),
    ("The Capital Grille", "steak", True), ("Harbor Grill", "american", True),
    ("Sushi Zen", "sushi", True), ("Bluebird Bistro", "american", True),
    ("Thai Basil Kitchen", "thai", True), ("Cantina Rosa", "mexican", True),
]
_FAST = [("Chipotle Mexican Grill", "mexican"), ("Shake Shack", "burger"),
         ("Panera Bread", "cafe"), ("Joe's Pizza", "pizza")]
_COFFEE = ["Starbucks", "Blue Bottle Coffee", "Peet's Coffee"]
_BARS = ["Brick & Barrel Tavern", "Night Owl Bar"]

_MENUS = {
    "italian": [("Chicken Parmigiana", 21.99), ("Fettuccine Alfredo", 19.49), ("Lasagna Classico", 20.99),
                ("Caesar Salad", 11.99), ("Calamari", 13.49), ("Tiramisu", 8.99), ("Iced Tea", 3.49)],
    "steak": [("Filet Mignon 8oz", 54.00), ("NY Strip 14oz", 58.00), ("Wedge Salad", 14.00),
              ("Lobster Mac", 22.00), ("Creamed Spinach", 12.00), ("Sparkling Water", 7.00)],
    "american": [("Cheeseburger", 17.50), ("Grilled Salmon", 26.00), ("Cobb Salad", 16.00),
                 ("Fish Tacos", 18.00), ("Truffle Fries", 9.00), ("Lemonade", 4.50)],
    "sushi": [("Rainbow Roll", 15.95), ("Spider Roll", 14.95), ("Sashimi Platter", 32.00),
              ("Miso Soup", 4.50), ("Edamame", 6.00), ("Green Tea", 3.00)],
    "thai": [("Pad Thai", 15.95), ("Green Curry", 16.95), ("Tom Yum Soup", 8.95),
             ("Spring Rolls", 7.95), ("Thai Iced Tea", 4.95)],
    "mexican": [("Carne Asada Plate", 19.95), ("Enchiladas Verdes", 16.95), ("Burrito Bowl", 11.45),
                ("Chips & Guacamole", 7.95), ("Horchata", 3.95)],
    "burger": [("ShackBurger", 8.89), ("Fries", 4.49), ("Chicken Shack", 9.29), ("Shake", 6.29)],
    "cafe": [("Turkey Sandwich", 11.29), ("Broccoli Cheddar Soup", 7.49), ("Greek Salad", 10.99),
             ("Iced Coffee", 3.29)],
    "pizza": [("Cheese Slice", 4.50), ("Pepperoni Slice", 5.25), ("Garlic Knots", 5.00), ("Soda", 2.75)],
    "coffee": [("Latte", 5.45), ("Cappuccino", 5.15), ("Americano", 3.95), ("Cold Brew", 4.95),
               ("Croissant", 3.75), ("Blueberry Muffin", 3.45)],
    "bar": [("IPA Draft", 8.00), ("Old Fashioned", 15.00), ("Margarita", 13.00), ("Wings", 14.00),
            ("Loaded Nachos", 13.50)],
}

_SUPPLIES = [("Copy Paper 10 Ream", 54.99), ("BIC Pens 12pk", 6.49), ("Black Toner Cartridge", 89.99),
             ("Sticky Notes 24pk", 18.99), ("File Folders 100ct", 14.99), ("Stapler", 12.49),
             ("Desk Organizer", 21.99), ("Whiteboard Markers 8pk", 11.99), ("Binder 2in", 7.99)]
_ELECTRONICS = [("27in Monitor", 279.99), ("Mechanical Keyboard", 129.99), ("USB-C Dock", 189.99),
                ("Wireless Mouse", 39.99), ("USB-C Cable 2pk", 19.99), ("Webcam 1080p", 89.99),
                ("Noise Cancelling Headset", 229.99), ("Laptop Stand", 49.99)]
_PRINTING = [("Color Printing 250 pages", 87.50), ("Vinyl Banner 3x6", 64.99),
             ("Business Cards 500ct", 42.00), ("Poster 24x36", 38.00)]
_PERSONAL = [
    ("Glow Day Spa", [("Massage 60 min", 120.00), ("Facial", 95.00)], "Gratuity"),
    ("Nordstrom", [("Men's Dress Shirt", 79.50), ("Leather Belt", 65.00), ("Socks 3pk", 24.00)], None),
    ("AMC Theatres", [("Adult Ticket", 16.49), ("IMAX Upgrade", 6.00), ("Large Popcorn", 9.99)], None),
    ("PetSmart", [("Dog Food 30lb", 64.99), ("Chew Toy", 12.99), ("Pet Bed", 49.99)], None),
    ("Sephora", [("Moisturizer", 48.00), ("Perfume 50ml", 98.00), ("Lip Balm", 18.00)], None),
    ("Total Wine & More", [("Cabernet Sauvignon", 34.99), ("Champagne", 49.99), ("Craft Beer 12pk", 21.99)], None),
]


# ---------------------------------------------------------------------------
# Receipt text
# ---------------------------------------------------------------------------

def _addr(r: random.Random, city_line: str) -> list[str]:
    return [f"{r.randint(100, 9999)} {r.choice(_STREETS)}", city_line,
            f"({r.randint(200, 989)}) {r.randint(200, 989)}-{r.randint(1000, 9999)}"]


def _row(desc: str, price: Decimal, qty: int = 1) -> str:
    return f"{qty} {desc:<26} ${price:>7}"


def _items(lines: list[tuple[str, int, Decimal]]) -> list[dict]:
    return [{"description": d, "amount": float(p * q)} for d, q, p in lines]


def _clock(t: time, seconds: bool = False) -> str:
    hour = t.hour % 12 or 12
    suffix = "AM" if t.hour < 12 else "PM"
    return f"{hour}:{t.minute:02d}:{t.second:02d} {suffix}" if seconds else f"{hour}:{t.minute:02d} {suffix}"


def _restaurant(r, name, cuisine, sit_down, when, city, tax_rate, card, party,
                target_total=None, inflate=Decimal(0)) -> tuple[Decimal, str, list[dict]]:
    """Bill text for a meal. With ``target_total``, the tip is chosen to land on it."""
    menu = _MENUS[cuisine]
    for _ in range(200):
        picked: dict[str, list] = {}
        for _seat in range(party):
            for dish, price in r.sample(menu, k=min(len(menu), r.choice([1, 2, 2]))):
                picked.setdefault(dish, [dish, 0, money(price)])[1] += 1
        lines = [(d, q, p) for d, q, p in picked.values()]
        subtotal = sum((p * q for _, q, p in lines), Decimal(0))
        tax = money(subtotal * tax_rate)
        if not sit_down:
            tip = Decimal(0)
        elif target_total is None:
            tip = money(subtotal * Decimal(r.choice(["0.18", "0.20", "0.20", "0.22"])))
        else:
            tip = target_total - subtotal - tax
            if not subtotal * Decimal("0.12") <= tip <= subtotal * Decimal("0.30"):
                continue
        break
    tip = max(tip, Decimal(0))
    total = subtotal + tax + tip + inflate

    text = [name.upper(), *_addr(r, city)]
    if sit_down:
        text += [f"Server: {r.choice(_SERVERS)}    Table {r.randint(2, 40)}", f"Guests: {party}"]
    else:
        text += [f"Order #{r.randint(100, 999)}", r.choice(["DINE IN", "TO GO"])]
    text.append(f"{when:%m/%d/%Y} {_clock(when.time())}")
    text += [_row(d, p * q, q) for d, q, p in lines]
    text += [f"Subtotal ${subtotal}", f"Tax ${tax}"]
    if sit_down:
        text.append(f"Tip ${tip}")
    text += [f"TOTAL ${total}", f"VISA ****{card}", "THANK YOU"]
    return total, "\n".join(text), _items(lines)


def _coffee(r, name, when, card) -> tuple[Decimal, str, list[dict]]:
    lines = [(d, 1, money(p)) for d, p in r.sample(_MENUS["coffee"], k=r.choice([1, 1, 2]))]
    subtotal = sum((p for _, _, p in lines), Decimal(0))
    tax = money(subtotal * _HOME[2])
    total = subtotal + tax
    text = [name.upper(), *_addr(r, _HOME[0]), f"Order #{r.randint(1000, 9999)}", "TO GO",
            f"{when:%d-%b-%Y} {_clock(when.time(), seconds=True)}",
            *[_row(d, p) for d, _, p in lines],
            f"Subtotal ${subtotal}", f"Tax ${tax}", f"Total ${total}", f"VISA ****{card}"]
    return total, "\n".join(text), _items(lines)


def _store(r, name, catalogue, when, card, k, city=_HOME[0], tax_rate=_HOME[2],
           prices=None) -> tuple[Decimal, str, list[dict]]:
    chosen = prices or [(d, 1, money(p)) for d, p in r.sample(catalogue, k=k)]
    subtotal = sum((p * q for _, q, p in chosen), Decimal(0))
    tax = money(subtotal * tax_rate)
    total = subtotal + tax
    text = [name.upper(), *_addr(r, city), f"{when:%m/%d/%Y} {_clock(when.time())}",
            *[_row(d, p * q, q) for d, q, p in chosen],
            f"SUBTOTAL ${subtotal}", f"TAX ${tax}", f"TOTAL ${total}", f"VISA ****{card}",
            "THANK YOU FOR SHOPPING"]
    return total, "\n".join(text), _items(chosen)


def _flight(r, person, when, home_code, dest_code, card):
    airline, code = r.choice([("Delta Air Lines", "DL"), ("United Airlines", "UA"),
                              ("Southwest Airlines", "WN")])
    fare = money(r.uniform(160, 520))
    taxes = money(fare * Decimal("0.075") + Decimal("11.20"))
    total = fare + taxes
    text = [airline.upper(), "E-TICKET RECEIPT", f"Passenger: {person.name.upper()}",
            f"Flight {code} {r.randint(100, 2999)} {home_code} -> {dest_code}",
            f"Flight {code} {r.randint(100, 2999)} {dest_code} -> {home_code}",
            f"Issued {when:%Y-%m-%d} {when:%H:%M}", "Itinerary: Round trip, Main Cabin",
            f"Base fare ${fare}", f"Taxes and fees ${taxes}", f"TOTAL ${total}", f"VISA ****{card}"]
    return airline, total, "\n".join(text), [{"description": "Airfare", "amount": float(total)}]


def _hotel(r, person, arrive: date, nights: int, city_name, city, tax_rate, checkout: datetime, card):
    brand = r.choice(["Marriott", "Hilton Garden Inn", "Hyatt Place"])
    name = f"{brand} {city_name}"
    rate = money(r.uniform(149, 289))
    room = rate * nights
    tax = money(room * (tax_rate + Decimal("0.04")))
    total = room + tax
    text = [name.upper(), *_addr(r, city), "GUEST FOLIO", f"Guest: {person.name}",
            f"Arrival {arrive:%m/%d/%Y}  Departure {checkout:%m/%d/%Y}",
            f"Room Rate ${rate} x {nights} Nights", f"Room Charge ${room}", f"Occupancy Tax ${tax}",
            f"TOTAL ${total}", f"Check out {_clock(checkout.time())}", f"VISA ****{card}"]
    return name, total, "\n".join(text), [{"description": f"Room x {nights} nights", "amount": float(room)}]


def _ride(r, when, city, card):
    company = r.choice(["Uber", "Lyft"])
    fare = money(r.uniform(11, 48))
    fee = money(r.uniform(1.5, 3.5))
    total = fare + fee
    text = [company.upper(), f"Trip with {r.choice(_DRIVERS)}", f"{when:%b %d, %Y} {_clock(when.time())}",
            f"Pickup: {r.randint(1, 999)} {r.choice(_STREETS)}, {city.split(',')[0]}",
            f"Dropoff: {r.randint(1, 999)} {r.choice(_STREETS)}", f"Trip fare ${fare}",
            f"Booking fee ${fee}", f"Total ${total}", f"VISA ****{card}"]
    return company, total, "\n".join(text), [{"description": "Trip fare", "amount": float(fare)}]


def _fuel(r, when, card):
    station = r.choice(["Shell", "Chevron"])
    price = Decimal(str(round(r.uniform(4.29, 5.19), 3)))
    gallons = Decimal(str(round(r.uniform(7.5, 14.5), 3)))
    total = money(price * gallons)
    text = [station.upper(), *_addr(r, _HOME[0]), f"{when:%m/%d/%y} {when:%H:%M}",
            f"PUMP {r.randint(1, 12)}", "UNLEADED", f"{gallons} GAL @ ${price}/GAL",
            f"FUEL TOTAL ${total}", f"VISA ****{card}"]
    return station, total, "\n".join(text), [{"description": "Unleaded", "amount": float(total)}]


def _parking(r, when, card):
    entry = when - timedelta(hours=r.randint(2, 9), minutes=r.randint(0, 59))
    total = money(r.choice([12, 15, 18, 20, 24, 28, 30]))
    name = "City Center Parking Garage"
    text = [name.upper(), *_addr(r, _HOME[0]), f"{when:%m/%d/%Y}",
            f"Entry {entry:%H:%M}  Exit {when:%H:%M}", f"Parking fee ${total}",
            f"TOTAL ${total}", f"VISA ****{card}"]
    return name, total, "\n".join(text), [{"description": "Parking", "amount": float(total)}]


def _personal(r, when, card):
    name, catalogue, extra = r.choice(_PERSONAL)
    chosen = [(d, 1, money(p)) for d, p in r.sample(catalogue, k=r.choice([1, 2]))]
    subtotal = sum((p for _, _, p in chosen), Decimal(0))
    tax = money(subtotal * _HOME[2])
    gratuity = money(subtotal * Decimal("0.2")) if extra else Decimal(0)
    total = subtotal + tax + gratuity
    text = [name.upper(), *_addr(r, _HOME[0]), f"{when:%m/%d/%Y} {_clock(when.time())}",
            *[_row(d, p) for d, _, p in chosen], f"Subtotal ${subtotal}", f"Tax ${tax}"]
    if extra:
        text.append(f"{extra} ${gratuity}")
    text += [f"TOTAL ${total}", f"VISA ****{card}"]
    return name, total, "\n".join(text), _items(chosen)


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------

class _Builder:
    def __init__(self, seed: int, now: datetime, months: int):
        self.r = random.Random(seed)
        self.now = now
        self.end = now.date() - timedelta(days=1)  # nothing dated today: it may not have happened yet
        self.start = self.end - timedelta(days=round(months * 30.44) - 1)
        self.months = months
        self.receipts: list[SyntheticReceipt] = []

    # -- dates and submission ------------------------------------------------

    def _when(self, day: date, kind: str) -> datetime:
        r = self.r
        if kind in ("restaurant", "client_meal"):
            hour, minute = r.choice([(12, 0), (12, 30), (13, 0), (18, 30), (19, 0), (19, 45), (20, 15)])
        elif kind == "coffee":
            hour, minute = r.randint(7, 9), 0
        elif kind == "bar":
            hour, minute = r.randint(0, 2), 0
        else:
            hour, minute = r.randint(8, 18), 0
        start = datetime.combine(day, time(hour, minute))
        return start + timedelta(minutes=r.randint(0, 29), seconds=r.randint(0, 59))

    def _weekday(self, day: date) -> date:
        """Most weekend days move to the nearest workday (Monday, or Friday at the end)."""
        if day.weekday() < 5 or self.r.random() >= 0.85:
            return day
        monday = day + timedelta(days=7 - day.weekday())
        friday = day - timedelta(days=day.weekday() - 4)
        if monday <= self.end:
            return monday
        return friday if friday >= self.start else day

    def _submitted(self, happened: datetime, lag_days: int | None = None) -> datetime:
        r = self.r
        if lag_days is None:
            lag_days = r.choices([0, 1, 2, 3, 4, 5, 7, 10, 14], weights=[15, 30, 20, 12, 8, 6, 4, 3, 2])[0]
        submitted = datetime.combine(happened.date() + timedelta(days=lag_days),
                                     time(r.randint(7, 21), r.randint(0, 59), r.randint(0, 59)))
        if submitted <= happened:
            submitted = happened + timedelta(minutes=r.randint(20, 240))
        if submitted > self.now:
            submitted = happened + (self.now - happened) * r.uniform(0.2, 0.9)
        return submitted

    def _add(self, person: Person, merchant: str, kind: str, total: Decimal, text: str,
             items: list[dict], happened: datetime, printed: str, **kw) -> SyntheticReceipt:
        receipt = SyntheticReceipt(
            person=person.key, merchant=merchant, kind=kind, amount=total,
            transaction_date=happened.date(), transaction_time=printed,
            submitted_at=kw.pop("submitted_at", None) or self._submitted(happened),
            line_items=items, raw_text=text, **kw,
        )
        self.receipts.append(receipt)
        return receipt

    def _random_day(self, first: date, last: date) -> date:
        first, last = max(first, self.start), min(last, self.end)
        return first + timedelta(days=self.r.randint(0, max(0, (last - first).days)))

    # -- everyday spending -----------------------------------------------------

    def meal(self, person, day, kind="restaurant", party=None, city=None, label="legit", **kw):
        r = self.r
        city_line, tax_rate = (city[1], city[3]) if city else (_HOME[0], _HOME[2])
        happened = self._when(day, kind)
        if kind == "coffee":
            name = r.choice(_COFFEE)
            total, text, items = _coffee(r, name, happened, person.card)
            return self._add(person, name, "coffee", total, text, items, happened,
                             _clock(happened.time(), seconds=True), label=label)
        if kind == "client_meal" or (kind == "restaurant" and r.random() < 0.6):
            name, cuisine = _pick_restaurant(r, budget="target_total" in kw)
            party = party or (r.randint(3, 5) if kind == "client_meal" else r.choice([1, 2, 2, 3]))
            total, text, items = _restaurant(r, name, cuisine, True, happened, city_line, tax_rate,
                                             person.card, party, **kw)
        else:
            name, cuisine = r.choice(_FAST)
            total, text, items = _restaurant(r, name, cuisine, False, happened, city_line, tax_rate,
                                             person.card, party or r.choice([1, 1, 2]))
        return self._add(person, name, "restaurant", total, text, items, happened,
                         _clock(happened.time()), label=label)

    def trip(self, person, day):
        r = self.r
        city = r.choice(_CITIES)
        nights = r.choice([1, 2, 2, 3])
        booked = datetime.combine(day - timedelta(days=r.randint(7, 21)),
                                  time(r.randint(8, 22), r.randint(0, 59)))
        if booked.date() >= self.start:
            airline, total, text, items = _flight(r, person, booked, "SNA", city[2], person.card)
            self._add(person, airline, "flight", total, text, items, booked, f"{booked:%H:%M}")
        for n in range(nights + 1):
            d = day + timedelta(days=n)
            if d > self.end:
                break
            if r.random() < 0.6:
                when = self._when(d, "ride")
                company, total, text, items = _ride(r, when, city[1], person.card)
                self._add(person, company, "ride", total, text, items, when, _clock(when.time()))
            if r.random() < 0.7:
                self.meal(person, d, "restaurant", city=city)
        checkout = datetime.combine(day + timedelta(days=nights), time(r.randint(7, 11), r.randint(0, 59)))
        if checkout.date() <= self.end:
            name, total, text, items = _hotel(r, person, day, nights, city[0], city[1], city[3],
                                              checkout, person.card)
            self._add(person, name, "hotel", total, text, items, checkout, _clock(checkout.time()))

    def errand(self, person, day, kind):
        r = self.r
        when = self._when(day, kind)
        if kind == "supplies":
            name = r.choice(["Staples", "Office Depot", "Amazon.com"])
            total, text, items = _store(r, name, _SUPPLIES, when, person.card, r.choice([1, 2, 3]))
        elif kind == "electronics":
            name = r.choice(["Best Buy", "Amazon.com"])
            total, text, items = _store(r, name, _ELECTRONICS, when, person.card, r.choice([1, 1, 2]))
        elif kind == "printing":
            name = "FedEx Office"
            total, text, items = _store(r, name, _PRINTING, when, person.card, r.choice([1, 2]))
        elif kind == "fuel":
            name, total, text, items = _fuel(r, when, person.card)
        elif kind == "parking":
            name, total, text, items = _parking(r, when, person.card)
        elif kind == "ride":
            name, total, text, items = _ride(r, when, _HOME[0], person.card)
        else:
            raise ValueError(kind)
        return self._add(person, name, kind, total, text, items, when, _clock(when.time()))

    def everyday(self):
        r = self.r
        month = self.start.replace(day=1)
        while month <= self.end:
            last = (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            for person in PEOPLE:
                for kind, rate in person.rates.items():
                    for _ in range(_poisson(r, rate * _SEASON[month.month])):
                        day = self._weekday(self._random_day(month, last))
                        if kind == "trip":
                            self.trip(person, day)
                        elif kind in ("meal", "client_meal", "coffee"):
                            self.meal(person, day, {"meal": "restaurant"}.get(kind, kind))
                        else:
                            self.errand(person, day, kind)
            month = last + timedelta(days=1)

    # -- planted fraud ----------------------------------------------------------

    def _count(self, scheme: str) -> int:
        return max(1, round(_FRAUD_PER_YEAR[scheme] * self.months / 12))

    def fraud(self):
        r = self.r
        people = {p.key: p for p in PEOPLE}
        legit = [x for x in self.receipts if x.label == "legit"]

        # Multiple reimbursements: the same paper claimed again
        old = [x for x in legit if x.kind in ("restaurant", "coffee", "supplies")
               and x.submitted_at < self.now - timedelta(days=50)]
        for original in r.sample(old, k=min(len(old), self._count("resubmission"))):
            later = original.submitted_at + timedelta(days=r.randint(7, 45), hours=r.randint(0, 8))
            self.receipts.append(replace(original, label="resubmission", copy_of=original,
                                         submitted_at=min(later, self.now - timedelta(hours=1)),
                                         photo=r.choice([0, 1])))
        dinners = [x for x in legit if x.kind == "restaurant" and "Guests: " in x.raw_text
                   and int(x.raw_text.split("Guests: ")[1].split()[0]) >= 3]
        for original in r.sample(dinners, k=min(len(dinners), self._count("shared_claim"))):
            colleague = r.choice([p for p in PEOPLE if p.key != original.person])
            text = original.raw_text.replace(f"****{people[original.person].card}", f"****{colleague.card}")
            later = min(original.submitted_at + timedelta(days=r.randint(1, 5)), self.now - timedelta(hours=1))
            self.receipts.append(replace(original, person=colleague.key, raw_text=text, label="shared_claim",
                                         copy_of=original, submitted_at=later, photo=1))

        # Overstated expenses
        spenders = [people[k] for k in ("maria", "james", "priya", "lena")]
        for _ in range(self._count("inflated_total")):
            person, day = r.choice(spenders), self._weekday(self._random_day(self.start, self.end))
            self.meal(person, day, "client_meal", party=2, label="inflated_total",
                      inflate=money(r.uniform(15, 60)))
        for _ in range(self._count("split_purchase")):
            person, day = r.choice(spenders), self._weekday(self._random_day(self.start, self.end))
            name, cuisine = _pick_restaurant(r, budget=True)
            first = self._when(day, "client_meal")
            for n in range(2):
                happened = first + timedelta(minutes=n * r.randint(3, 9))
                total, text, items = _restaurant(r, name, cuisine, True, happened, _HOME[0], _HOME[2],
                                                 person.card, 2, target_total=money(r.uniform(66, 74.9)))
                self._add(person, name, "restaurant", total, text, items, happened,
                          _clock(happened.time()), label="split_purchase",
                          submitted_at=self._submitted(happened, lag_days=r.choice([0, 1])))
        hugger = people["james"]
        for _ in range(self._count("threshold_hugging")):
            day = self._weekday(self._random_day(self.start, self.end))
            self.meal(hugger, day, "client_meal", party=2, label="threshold_hugging",
                      target_total=money(r.uniform(70, 74.95)))
        spiker = people["tom"]
        month = (self.end - timedelta(days=r.randint(60, min(240, max(60, (self.end - self.start).days)))))
        month = max(month.replace(day=1), self.start)
        for _ in range(self._count("spend_spike")):
            day = self._weekday(self._random_day(month, month + timedelta(days=27)))
            when = self._when(day, "electronics")
            picks = [(d, 1, money(p)) for d, p in r.sample(_ELECTRONICS[:4] + _ELECTRONICS[6:7], k=r.choice([1, 2]))]
            total, text, items = _store(r, "Best Buy", _ELECTRONICS, when, spiker.card, 0, prices=picks)
            self._add(spiker, "Best Buy", "electronics", total, text, items, when, _clock(when.time()),
                      label="spend_spike")

        # Mischaracterized expenses
        for _ in range(self._count("personal_expense")):
            person = r.choice(PEOPLE)
            when = self._when(self._random_day(self.start, self.end), "personal")
            name, total, text, items = _personal(r, when, person.card)
            self._add(person, name, "personal", total, text, items, when, _clock(when.time()),
                      label="personal_expense")
        for _ in range(self._count("after_hours")):
            person = r.choice(spenders)
            day = self._random_day(self.start, self.end)
            day += timedelta(days=(5 - day.weekday()) % 7)  # Saturday, small hours of Friday night
            if day > self.end:
                day -= timedelta(days=7)
            when = self._when(day, "bar")
            name = r.choice(_BARS)
            total, text, items = _restaurant(r, name, "bar", True, when, _HOME[0], _HOME[2],
                                             person.card, r.randint(2, 4))
            self._add(person, name, "bar", total, text, items, when, _clock(when.time()), label="after_hours")


def _pick_restaurant(r: random.Random, budget: bool = False) -> tuple[str, str]:
    """A sit-down restaurant; ``budget`` leaves out the steakhouse."""
    options = [(n, c) for n, c, _ in _RESTAURANTS if not (budget and c == "steak")]
    return r.choice(options)


def _poisson(r: random.Random, mean: float) -> int:
    """Knuth's method; fine for the small means used here."""
    limit, k, p = math.exp(-mean), 0, 1.0
    while True:
        p *= r.random()
        if p <= limit:
            return k
        k += 1


def generate(seed: int = 2026, now: datetime | None = None, months: int = 12) -> list[SyntheticReceipt]:
    """Receipts covering the ``months`` before ``now``, in submission order."""
    builder = _Builder(seed, now or datetime.utcnow().replace(microsecond=0), months)
    builder.everyday()
    builder.fraud()
    return sorted(builder.receipts, key=lambda x: x.submitted_at)
