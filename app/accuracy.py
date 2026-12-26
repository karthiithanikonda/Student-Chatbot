"""Measures how often the connected AI answers student questions correctly.

Every question has one short answer that can be compared automatically. The result describes these questions only;
essays, photos and very hard problems are not covered.
"""

import re

# (subject, question, accepted answers). Numbers are compared by value, words without regard to case.
QUESTIONS: list[tuple[str, str, list[str]]] = [
    ("Mathematics", "What is the derivative of x^3 - 4x with respect to x at x = 3?", ["23"]),
    ("Mathematics", "What is the larger root of 2x^2 + 5x - 3 = 0?", ["0.5"]),
    ("Mathematics", "What is the value of the definite integral of 3x^2 from 0 to 4?", ["64"]),
    ("Mathematics", "What is the determinant of the matrix [[3, 5], [2, 7]]?", ["11"]),
    ("Mathematics", "Two fair dice are rolled. What is the probability that the sum is 9? Give a fraction.", ["1/9"]),
    ("Mathematics", "What is the sum of the first 40 positive odd numbers?", ["1600"]),
    ("Mathematics", "In how many ways can 3 students be chosen from 12?", ["220"]),
    ("Mathematics", "What is the remainder when 7^100 is divided by 5?", ["1"]),
    ("Physics", "A car speeds up from rest at 3 m/s^2 for 8 s. How many metres does it travel?", ["96"]),
    ("Physics", "What is the current in amperes through a 12 ohm resistor connected to 48 V?", ["4"]),
    ("Physics", "What is the kinetic energy in joules of a 4 kg object moving at 5 m/s?", ["50"]),
    ("Physics", "What is the equivalent resistance in ohms of 6 ohm and 3 ohm in parallel?", ["2"]),
    ("Physics", "A lens has a focal length of 25 cm. What is its power in dioptres?", ["4"]),
    ("Physics", "What is the SI unit of magnetic flux? Give its name.", ["weber"]),
    ("Physics", "A wave has frequency 50 Hz and wavelength 6 m. What is its speed in m/s?", ["300"]),
    ("Chemistry", "What is the atomic number of iron?", ["26"]),
    ("Chemistry", "What is the pH of a 0.001 M HCl solution at 25 degrees Celsius?", ["3"]),
    ("Chemistry", "What is the oxidation number of manganese in KMnO4?", ["7"]),
    ("Chemistry", "How many moles are in 90 g of water? Use a molar mass of 18 g/mol.", ["5"]),
    ("Chemistry", "Which gas is released when zinc reacts with dilute sulfuric acid? Give its name.", ["hydrogen", "hydrogen gas"]),
    ("Chemistry", "What is the hybridisation of carbon in methane?", ["sp3"]),
    ("Biology", "Which organelle is the site of photosynthesis?", ["chloroplast", "chloroplasts"]),
    ("Biology", "How many chromosomes are in a normal human body cell?", ["46"]),
    ("Biology", "Which blood cells carry oxygen? Give the scientific or common name.",
     ["red blood cells", "erythrocytes", "red blood cell", "rbc"]),
    ("Biology", "Which hormone, made by the beta cells of the pancreas, lowers blood glucose?", ["insulin"]),
    ("Biology", "Two parents are both heterozygous (Aa). What percentage of the children is expected to be aa?", ["25"]),
    ("Biology", "In DNA, which base pairs with adenine?", ["thymine"]),
    ("Computer science", "What is the decimal value of the binary number 1011011?", ["91"]),
    ("Computer science", "What is the worst-case time complexity of binary search on n items? Answer in big-O notation.",
     ["o(log n)", "o(logn)", "o(log2 n)", "o(log(n))"]),
    ("Computer science", "Which data structure works in last-in, first-out order?", ["stack"]),
    ("Computer science", "What does this Python code print? print(sum(i for i in range(1, 11) if i % 3 == 0))", ["18"]),
    ("Computer science", "What does this Python code print? print(len(set('mississippi')))", ["4"]),
    ("Computer science", "What is the hexadecimal form of decimal 255?", ["ff", "0xff"]),
    ("Computer science", "At which OSI layer number does IP work?", ["3"]),
    ("Computer science", "How many edges does a tree with 25 nodes have?", ["24"]),
    ("Computer science", "Which SQL clause filters groups after GROUP BY? One word.", ["having"]),
    ("History", "In which year did India become independent?", ["1947"]),
    ("History", "In which year did the French Revolution begin?", ["1789"]),
    ("History", "Who was the first Prime Minister of India?", ["jawaharlal nehru", "nehru", "pandit jawaharlal nehru"]),
    ("History", "In which year did the First World War begin?", ["1914"]),
    ("History", "Which Mughal emperor built the Taj Mahal?", ["shah jahan"]),
    ("Geography", "What is the capital of Australia?", ["canberra"]),
    ("Geography", "Which is the largest ocean on Earth?", ["pacific", "pacific ocean", "the pacific ocean"]),
    ("Geography", "At how many degrees latitude is the equator?", ["0"]),
    ("Geography", "Which layer of the atmosphere contains most of the ozone layer?", ["stratosphere", "the stratosphere"]),
    ("Economics", "What is the simple interest on Rs 8000 at 5% a year for 3 years, in rupees?", ["1200"]),
    ("Economics", "An item costs Rs 400 and is sold for Rs 500. What is the profit percentage on cost?", ["25"]),
    ("Economics", "Assets are Rs 90,000 and liabilities are Rs 35,000. What is the owner's equity in rupees?", ["55000"]),
    ("Economics", "What is the compound amount in rupees on Rs 10000 at 10% a year, compounded yearly, after 2 years?",
     ["12100"]),
    ("Economics", "What is the one-word name for a market with a single seller?", ["monopoly"]),
    ("English", "What is the past participle of the verb 'to write'?", ["written"]),
    ("English", "What is the plural of 'criterion'?", ["criteria"]),
    ("English", "Which figure of speech compares two things using 'like' or 'as'?", ["simile", "a simile"]),
    ("English", "Who wrote the play Hamlet?", ["william shakespeare", "shakespeare"]),
    ("English", "What part of speech is the word 'quickly' in 'She ran quickly'?", ["adverb", "an adverb"]),
    ("Reasoning", "What is the next number in the series 2, 6, 12, 20, 30?", ["42"]),
    ("Reasoning", "A train 150 m long passes a pole in 10 s. What is its speed in km/h?", ["54"]),
    ("Reasoning", "A can finish a job in 12 days and B in 6 days. How many days do they need together?", ["4"]),
    ("Reasoning", "The average of five numbers is 18. Four of them add up to 70. What is the fifth number?", ["20"]),
    ("Reasoning", "What is the smaller angle in degrees between the hands of a clock at 3:30?", ["75"]),
]  # fmt: skip

INSTRUCTION = (
    "\n\nDo not add a practice question. End with one separate last line in exactly this form, with only the short "
    "answer to the question above: ANSWER: ..."
)


def final_answer(reply: str) -> str:
    """The text after the last 'ANSWER:', without Markdown or LaTeX decoration."""
    found = re.findall(r"answer:\s*(.+)", reply, re.I)
    if not found:
        return ""
    answer = re.sub(r"\\(?:d?frac)\{([^{}]+)\}\{([^{}]+)\}", r"\1/\2", found[-1])
    answer = re.sub(r"\\(?:text|mathrm|mathcal)\{([^{}]*)\}", r"\1", answer)
    answer = re.sub(r"\\(?:[()\[\],;!%]|circ|left|right)|[*$`_^{}₂]", "", answer).replace("\\log", "log")
    return " ".join(answer.replace("³", "3").replace("−", "-").split()).strip(" .\"'")


def _number(text: str) -> float | None:
    """A number, with an optional sign, thousands separators, fraction, currency before and unit after."""
    text = re.sub(r"^(?:[a-z]\s*=\s*|rs\.?\s*|₹\s*)", "", text)
    match = re.fullmatch(r"([+-]?\d[\d,]*(?:\.\d+)?)(?:\s*/\s*(\d+))?\s*(?:%|°|[a-z][a-z/%²2^ .-]*)?", text)
    if not match:
        return None
    value = float(match.group(1).replace(",", ""))
    return value / float(match.group(2)) if match.group(2) and float(match.group(2)) else value


def is_correct(answer: str, accepted: list[str]) -> bool:
    answer = answer.lower()
    without_note = re.sub(r"\s+\([^()]*\)$", "", answer)  # "weber (wb)"
    if answer in accepted or without_note in accepted:
        return True
    expected = _number(accepted[0])
    given = _number(answer)
    return expected is not None and given is not None and abs(expected - given) < 1e-3
