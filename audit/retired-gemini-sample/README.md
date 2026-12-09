# Retired: Gemini free-tier judge sample

Before the final design was fixed, Gemini 3.5 Flash was tried as a third judge on the free tier, which allows only
20 requests per day per model. These are the raw records of that trial (2 answer batches, 9 passage pools).

They are not used in the paper, for two reasons:

1. **Coverage.** At 20 requests a day, Gemini could only ever grade a small sample.
2. **Family overlap.** Gemini and Gemma are both Google models, so Gemini grading Gemma's answers risks the
   same-family preference that the design otherwise avoids.

Claude Haiku 5.5, from a family distinct from every generator, replaced it and grades every answer and passage.
