---
name: validation-opensharing
description: What to listen for and what to have shown when a partner shares data with customers through OpenSharing.
---

# Data sharing (OpenSharing)

The partner [shares data through OpenSharing](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation), and Databricks tests one small share before the partner can list data in the Marketplace.

Each line has the checklist item and its page. Do not read them out. The app asks every partner type for a video and a diagram; this type's page does not list them.

## In the video: the test share

[Sample data is fine](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation#prerequisites).

- `delta_sharing.demo` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation): create the share and the recipient, and show the shared table.
- `delta_sharing.privileges` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation#prerequisites): a user with CREATE SHARE and CREATE RECIPIENT, or both created without an error.
- `delta_sharing.test_share` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation#step-1-create-the-test-share): the validation share, with at least one table in it.
- `delta_sharing.recipient` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation#step-2-create-the-recipient): the recipient, created with the sharing identifier of Databricks.
- `delta_sharing.grant` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation#step-2-create-the-recipient): SELECT on the share for that recipient, and nothing more.

## In the video: sharing inside a product

Only when sharing is built into the partner's product.

- `delta_sharing.guided_setup` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation): a customer sets up sharing in the product's own screens, from start to finish. A working product, not a mockup.
- `delta_sharing.patterns` [page](https://isvpartners.databricks.com/docs/data-collaboration/sharing-patterns): which pattern it follows, and how receivers sign in and get access. There are three:
  - Databricks to Databricks: by sharing identifier, with no token to exchange. Tables, views, volumes, notebooks, models and more.
  - Databricks to another platform: with bearer tokens or OIDC. Tables and views only.
  - Another platform to Databricks: the data comes in through ingestion.

## In the diagram

- `delta_sharing.diagram` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation): the data, the share, who receives it, and how each side signs in.

## Not now

- `delta_sharing.share_validated` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation#validation-process): Databricks tests the share after the package is sent. The share stays until Databricks confirms.
- `delta_sharing.allowlist` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation#step-3-cleanup-after-validation): Databricks then allows the account to share in the Marketplace.
- `delta_sharing.cleanup` [page](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation#step-3-cleanup-after-validation): only after that, the partner drops the share and the recipient.

## Our own advice (not from a Databricks page)

**Words that hint at the question.** A hint is a reason to ask, not an answer.

- `embeds_sharing`: "our customers share from our product", "a share button", "data exchange", "we send it to their Databricks from our app"

**Words partners use for the rest:** "Delta Sharing" (the older name of OpenSharing), "data provider", "data product", "listing", "recipients", "share", "activation link".

**Questions that settle several.** Two or three are enough for the whole talk.

- "What data do you share, and who gets it?"
- "Who sets up each share, and where?" This settles whether sharing is built in.
- If it is built in: "Where do the receivers work with the data, and how do they get access?" This gives the pattern and the sign-in.

**A good video** of the test share takes about three minutes: run the statements from the page one after the other, then open the share in Catalog Explorer and show its table and its recipient. If sharing is built in, add one clip of the product's own screens, from the first click to the data at the receiver.

**Easy to forget:** the grant after the recipient is made, a look at the table inside the share, and to keep the share after recording.

**The sharing identifier** is on the page for the recipient. Send the partner there, and never type it from memory.

**For building questions:** load `rest-api` or `python-sdk` of the Partner AI Dev-Kit.
