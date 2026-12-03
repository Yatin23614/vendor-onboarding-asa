# ADR-0015: Public policies and Zamp.ai identity

**Status:** Accepted
**Date:** 2026-12-03

## Context

The owner asked for privacy, trademark and other policy links in the footer, identified the project as under Zamp.ai, and requested the company logo. Notices must be readable before sign-in and by vendors and staff, without exposing private application records or internal review reasons.

## Decision

- Add a footer to both public and signed-in shells, a public policy center and ten notices: privacy, terms, cookies, trademarks/copyright, acceptable use, accessibility, security reporting, data requests, third-party notices, and contact/legal information.
- Use frontend routes `/policies` and `/policies/:slug`. No new backend endpoint is needed; existing API role requirements stay unchanged. Public page availability does not grant access to private APIs.
- Use Zamp.ai's official wordmark from `https://www.zamp.ai/images/Home/logos/zamp_white.svg`. The favicon uses its official icon geometry from `https://www.zamp.ai/images/Home/v2/zamp_icon.svg` on a contrasting tile. Assets are served locally; no corporate tracking scripts are imported.
- Link the official corporate [privacy policy](https://www.zamp.ai/privacy-policy), [terms](https://www.zamp.ai/terms-of-use) and [contact page](https://www.zamp.ai/contact). The corporate privacy notice identifies Varni Labs; local notices describe the actual portal rather than copying corporate promises or asserting that corporate certifications cover this installation.
- Document `vo_session` (up to seven days, server inactivity limit twelve hours) and `pip-minimised` local storage. No marketing-cookie controls or nonfunctional consent banner are added because this portal contains no advertising/analytics integrations.
- Explain optional document-reading providers, retention limits, the scheduled draft cleanup, conditional data rights and safe contact paths without exposing vendor review reasons. Avoid invented legal addresses, email addresses, registered marks, jurisdiction, retention promises or accessibility certification claims.
- Build-time public variables `VITE_POLICY_OPERATOR`, `VITE_POLICY_CONTACT_EMAIL`, `VITE_POLICY_ADDRESS`, `VITE_POLICY_COUNTRY` and `VITE_POLICY_RETENTION_NOTICE` permit deployment-specific details. The operator defaults to Zamp.ai; an absent email uses the verified corporate contact URL. Docker and Compose forward these build arguments.
- Serve actual font and interface license texts under `/assets/legal-v1/`, the existing public static mount. Public files outside `/assets` would otherwise receive the SPA shell. Treat this directory as versioned immutable content; use a new directory version if license contents change.

## Limits and publication details

These notices describe the shipped portal and link corporate documents; they are not a claim that every legal requirement in every country is satisfied. Before real-data use, the responsible organization must confirm its legal identity, contact/address details, applicable agreements, processing providers, locations, retention schedule and any required local wording. Brand ownership is not granted by the open-source licenses.

## Validation

Check footer destinations and anchors, safe configuration, real license files, the vendor text guard, and cookie durations against backend constants. Exercise every public notice as a signed-out visitor, staff member and vendor at desktop and 380px. Verify that private APIs still reject anonymous access, that policy pages work on direct load, and that license responses contain text rather than the SPA shell. Check build, existing frontend units and interface-delivery tests.

Reference guidance: [ICO privacy notices](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/individual-rights/the-right-to-be-informed/what-privacy-information-should-we-provide/), [ICO cookies](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/guide-to-pecr/cookies-and-similar-technologies/), [USPTO trademarks and copyright](https://www.uspto.gov/trademarks/basics/trademark-patent-copyright), [W3C accessibility](https://www.w3.org/WAI/fundamentals/accessibility-intro/). These inform content structure without assuming a particular jurisdiction applies.
