# Agent 07 — Objavljivanje na sajt (WordPress Publishing)

Ovaj agent je deterministički i ne koristi AI model.
Objavljuje isključivo sadržaj koji je vlasnik odobrio, i to tačno onu verziju koju je odobrio (provera hash vrednosti u bazi).
Pre svake objave poziva proveru (publish gate) u bazi. Ako ishod objave nije potvrđen, posao ide u stanje „nepoznato“ i ne ponavlja se dok se ne proveri na sajtu, kako ne bi došlo do dupliranja.
