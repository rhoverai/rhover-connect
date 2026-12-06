import { describe, expect, it } from "vitest";
import { question, same, suggest, words } from "../../src/suggest.js";

const SPECIALTIES = [
  { id: "trademark_registration", label: "Trademark registration", active: true },
  { id: "trademark_disputes", label: "Trademark disputes", active: true },
  { id: "immigration", label: "Immigration law", active: true },
  { id: "retired", label: "Patent prosecution", active: false },
];
const JURISDICTIONS = [
  { id: "US", label: "United States (federal, USPTO)" },
  { id: "US-CA", label: "California" },
  { id: "US-NY", label: "New York" },
];

describe("suggest", () => {
  it("suggests exactly one confident practice area", () => {
    const pick = suggest("We are registering a trademark for our bakery in California.", SPECIALTIES, JURISDICTIONS);
    expect(pick?.practiceArea.id).toBe("trademark_registration");
    expect(pick?.jurisdiction?.id).toBe("US-CA");
  });

  it("is silent when the text is vague or matches more than one area", () => {
    expect(suggest("I need help with my trademark.", SPECIALTIES, JURISDICTIONS)).toBeNull();
    expect(suggest("trademark registration and trademark disputes", SPECIALTIES, JURISDICTIONS)).toBeNull();
    expect(suggest("How do I bake bread?", SPECIALTIES, JURISDICTIONS)).toBeNull();
    expect(suggest("", SPECIALTIES, JURISDICTIONS)).toBeNull();
  });

  it("never suggests an inactive practice area", () => {
    expect(suggest("patent prosecution", SPECIALTIES, JURISDICTIONS)).toBeNull();
  });

  it("leaves the place out when it is not clear", () => {
    const both = suggest("immigration lawyers in New York or California", SPECIALTIES, JURISDICTIONS);
    expect(both?.practiceArea.id).toBe("immigration");
    expect(both?.jurisdiction).toBeUndefined();
    const nowhere = suggest("a dispute over a trademark", SPECIALTIES, JURISDICTIONS);
    expect(nowhere?.practiceArea.id).toBe("trademark_disputes");
    expect(nowhere?.jurisdiction).toBeUndefined();
  });

  it("reads plurals, case and accents", () => {
    expect(words("Trademarks DISPUTES Imigración")).toEqual(["trademark", "disput", "imigrac"]);
    const [ing, ation, ed] = words("registering registration registered") as [string, string, string];
    expect(same(ing, ation) && same(ation, ed)).toBe(true);
    expect(same("trad", "trademark")).toBe(false);
    expect(suggest("TRADEMARK DISPUTES in the United States", SPECIALTIES, JURISDICTIONS)?.jurisdiction?.id).toBe("US");
  });

  it("reads at most 2000 characters", () => {
    expect(suggest(`${"x ".repeat(1000)} immigration`, SPECIALTIES, JURISDICTIONS)).toBeNull();
  });
});

describe("question", () => {
  it("asks in plain words", () => {
    expect(question("Trademark registration", "California")).toBe(
      "Need help with trademark registration in California?",
    );
    expect(question("US tax", undefined)).toBe("Need help with US tax?");
  });
});
