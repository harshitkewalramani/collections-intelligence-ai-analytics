-- Static methodology notice; it returns fixed text and measures nothing.
-- The synthetic targeting and campaign fields contain no strategy-change date, no treatment definition and
-- no randomised control group, so a causal effect of targeting cannot be estimated from this package.
SELECT
  'targeting intervention' AS object,
  'not identifiable from the targeting and campaign fields in this package' AS conclusion,
  'Requires a strategy-change date, a treatment definition and a control group or policy metadata' AS required_input;
