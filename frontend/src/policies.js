// Portal-specific notices. Corporate policies remain linked at their official URLs.
// These public values are embedded at build time; never put secrets in VITE_* settings.
export const CORPORATE = {
  name: 'Zamp.ai',
  website: 'https://www.zamp.ai/',
  privacy: 'https://www.zamp.ai/privacy-policy',
  terms: 'https://www.zamp.ai/terms-of-use',
  contact: 'https://www.zamp.ai/contact',
}

export function policySettings(env = import.meta.env || {}) {
  const email = (env.VITE_POLICY_CONTACT_EMAIL || '').trim()
  return {
    operator: (env.VITE_POLICY_OPERATOR || '').trim() || CORPORATE.name,
    email: /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/.test(email) ? email : '',
    address: (env.VITE_POLICY_ADDRESS || '').trim(),
    country: (env.VITE_POLICY_COUNTRY || '').trim(),
    retention: (env.VITE_POLICY_RETENTION_NOTICE || '').trim(),
  }
}

export const POLICY_SETTINGS = policySettings()
export const POLICY_UPDATED = '3 December 2026'
export const LICENSES = [
  { name: 'Inter Tight', license: 'SIL Open Font License 1.1', href: '/assets/legal-v1/InterTight-OFL.txt' },
  { name: 'React', license: 'MIT', href: '/assets/legal-v1/React-19.1.0.txt' },
  { name: 'React DOM', license: 'MIT', href: '/assets/legal-v1/ReactDOM-19.1.0.txt' },
  { name: 'React Router', license: 'MIT', href: '/assets/legal-v1/ReactRouter-7.6.2.txt' },
]

export const POLICIES = [
  {
    slug: 'privacy', title: 'Privacy Policy', summary: 'What this portal collects, how it is used, and your choices.',
    corporate: { label: 'Zamp.ai corporate privacy policy', href: CORPORATE.privacy },
    sections: [
      { id: 'scope', title: 'About this notice', paragraphs: [
        'This notice describes the vendor onboarding portal, a project under Zamp.ai. Read it alongside the linked corporate privacy policy and any agreement with the organization handling your submission. The corporate notice identifies Varni Labs and explains how responsibilities can differ when a customer supplies information.',
      ] },
      { id: 'information', title: 'Information you provide', bullets: [
        'Account details, including your name, business email, company name and password credentials.',
        'Company and contact information, business addresses, tax identifiers, bank details and documents you submit.',
        'Saved form drafts, requests for corrections, help questions and correspondence associated with your submission.',
        'Technical information such as session activity, IP address, browser information and access records needed to operate the service.',
      ] },
      { id: 'purpose', title: 'How information is used', paragraphs: [
        'Information supports account access, document reading, processing your application, communication, payment setup and the ongoing business relationship. Only send information you are authorized to provide. Avoid unrelated personal documents.',
        'Some steps are automated. A status or help response is not a promise of a business contract. Contact the procurement team if you need a person to look at your application.',
      ] },
      { id: 'sharing', title: 'Access and service providers', paragraphs: [
        'Authorized staff handle applications according to their assigned access. Hosting, file storage and document-reading providers may process information when those services are enabled. A help provider may receive your question and relevant help text when that feature is enabled.',
        'Ask the procurement team which providers and processing locations apply to your deployment before sending sensitive material. Provider terms and the applicable business agreement govern those services. The portal itself has no advertising integrations.',
      ] },
      { id: 'retention', title: 'How long information is kept', paragraphs: [
        'Saved drafts are removed when submitted or deleted. Drafts untouched for 30 days are eligible for removal by the scheduled housekeeping job. This depends on that job being run.',
        'Submitted records, documents, messages and associated history do not have one automatic deletion deadline in this application. Retention depends on business needs, legal duties and the arrangements for this deployment. Ask for the applicable retention schedule.',
      ] },
      { id: 'choices', title: 'Your choices and requests', paragraphs: [
        'Depending on applicable law, you may request access, correction, deletion, a portable copy, restriction of use or object to certain uses. Where processing relies on your permission, you may withdraw it. Some records may need to be retained for legal or business reasons.',
        'Use the Data Requests page to contact the appropriate team. The team may need to confirm your identity using proportionate information. You may also contact the relevant data protection authority where applicable.',
      ] },
    ],
  },
  {
    slug: 'terms', title: 'Terms of Use', summary: 'The terms for using this vendor onboarding workspace.',
    corporate: { label: 'Zamp.ai corporate terms of use', href: CORPORATE.terms },
    sections: [
      { id: 'scope', title: 'Purpose and applicable terms', paragraphs: [
        'This portal supports business vendor onboarding under Zamp.ai. Read the linked corporate terms and any signed agreement that applies to your organization. These portal notes describe intended use and do not replace those agreements or mandatory local rights.',
      ] },
      { id: 'authority', title: 'Use your own authorized account', bullets: [
        'Use the portal only when you are authorized to act for the business whose details you submit.',
        'Keep account credentials private, provide accurate information and correct errors promptly.',
        'Upload only documents you have permission to share and use the portal for its intended business purpose.',
      ] },
      { id: 'submissions', title: 'Submissions and business agreements', paragraphs: [
        'Submitting information lets the responsible organization process your application and contact you. You retain your existing rights in your documents; submitting them does not transfer ownership to this portal.',
        'An application status is not a purchase order, payment commitment, guarantee of acceptance or signed supplier agreement. Separate commercial agreements govern purchases and payments. This portal does not sell subscriptions or collect checkout payments from vendors.',
      ] },
      { id: 'availability', title: 'Service availability and changes', paragraphs: [
        'Features may be updated or temporarily unavailable. Keep copies of important documents and contact the procurement team if an interruption affects a deadline. The portal does not promise uninterrupted availability.',
        'Access may be limited where an account is no longer authorized or its use threatens the service. No wording here excludes rights that applicable law does not allow to be excluded.',
      ] },
    ],
  },
  {
    slug: 'cookies', title: 'Cookie Policy', summary: 'A clear inventory of browser cookies and preferences.',
    sections: [
      { id: 'storage', title: 'What this portal stores in your browser', paragraphs: [
        'The current application uses a sign-in cookie and a local preference for the help panel. It does not include advertising cookies or third-party analytics scripts. Fonts and brand images are served from this portal.',
      ], table: { headings: ['Item', 'Purpose', 'Duration'], rows: [
        ['vo_session — first-party cookie', 'Keeps your signed-in session connected to your account. It is unavailable to page scripts.', 'Up to 7 days; the server also ends access after 12 hours of inactivity. Signing out removes the cookie.'],
        ['pip-minimised — local storage', 'Remembers whether you minimized the help panel. It contains a preference, not your form or documents.', 'Until you clear site storage or the preference is changed.'],
      ] } },
      { id: 'choices', title: 'Your browser controls', paragraphs: [
        'You can block or delete cookies and local storage through your browser settings. Blocking the sign-in cookie prevents signed-in features from working. Clearing the help preference only resets the panel display.',
        'There are no optional tracking switches in this version because optional tracking tools are not installed. No consent banner is shown for tools the portal does not use. Any later optional tracking must have its notice and choices added before it is enabled where required.',
      ] },
      { id: 'other-sites', title: 'Links to company websites', paragraphs: [
        'Following a link to the Zamp.ai corporate website opens a separate service. Its own cookie notice and privacy policy apply there; its technology is not embedded into this portal by these links.',
      ] },
    ],
  },
  {
    slug: 'trademarks', title: 'Trademarks & Copyright', summary: 'Zamp.ai branding, content ownership and permitted references.',
    sections: [
      { id: 'brand', title: 'Zamp.ai branding', paragraphs: [
        'This vendor onboarding project is presented under Zamp.ai. The Zamp logo and name identify the company and remain subject to their owner’s rights. This notice does not assert that a particular mark is registered.',
        'Do not reuse a company name or logo in a way that misrepresents ownership, authorization, sponsorship or endorsement. Contact Zamp.ai for permission for uses beyond identifying or referring to the service.',
      ] },
      { id: 'content', title: 'Content and submitted documents', paragraphs: [
        'Website materials and submitted documents remain subject to the rights of their respective owners. Do not reproduce protected material beyond your authorization, the applicable license or rights provided by law.',
        'Third-party software and fonts retain their own terms. An ownership notice in the footer does not override an open-source license or transfer ownership of documents you upload.',
      ] },
      { id: 'design', title: 'Design reference and credits', paragraphs: [
        '6Minded was a visual design reference. This portal is a Zamp.ai project and is not represented as a 6Minded service or as endorsed by 6Minded. The typography uses the open-licensed Inter Tight font; the decorative orbit artwork is drawn locally.',
      ] },
      { id: 'concerns', title: 'Rights concerns', paragraphs: [
        'If you believe material on this portal infringes your rights, contact the team with the page address, a description of the material and information showing your authority to make the request. Do not include unrelated confidential documents.',
      ] },
    ],
  },
  {
    slug: 'acceptable-use', title: 'Acceptable Use', summary: 'Keep the workspace accurate, respectful and available.',
    sections: [
      { id: 'permitted', title: 'Use the service responsibly', bullets: [
        'Provide truthful details and keep submissions relevant to the business you represent.',
        'Respect other people’s privacy and intellectual property.',
        'Keep messages professional and notify the team if you notice a problem.',
      ] },
      { id: 'prohibited', title: 'Do not misuse access', bullets: [
        'Do not impersonate anyone, share account credentials or attempt to access information outside your permission.',
        'Do not upload malicious software, unlawful material or content you are not authorized to share.',
        'Do not disrupt the portal, overwhelm it with automated requests or attempt to bypass access restrictions.',
        'Do not publish private information obtained through your access or reuse the portal to contact people for unrelated marketing.',
      ] },
      { id: 'response', title: 'If something goes wrong', paragraphs: [
        'Access may be limited while the responsible team resolves a problem. Contact procurement for help with your account or submission. Only test the system when you have explicit authorization and an agreed scope.',
      ] },
    ],
  },
  {
    slug: 'accessibility', title: 'Accessibility', summary: 'Using the portal with your device, keyboard and assistive tools.',
    sections: [
      { id: 'approach', title: 'Our approach', paragraphs: [
        'The interface is designed to support keyboard navigation, visible focus, labeled form controls, readable text and status messages that do not rely on color alone. It also responds to reduced-motion, increased-contrast and supported high-contrast settings.',
        'These features are an accessibility effort, not a claim of independent certification or universal compatibility. Your browser, assistive software and the accessibility of uploaded documents can affect the experience.',
      ] },
      { id: 'using', title: 'Ways to use the portal', bullets: [
        'Use Tab and Shift+Tab to move through controls; use Enter or Space where appropriate to activate them.',
        'Use browser zoom and your device’s text or contrast settings.',
        'On signed-in pages, use the Skip to content link to move past the main navigation.',
      ] },
      { id: 'help', title: 'Tell us about a barrier', paragraphs: [
        'Contact the team with the page, what you were trying to do and the browser or assistive tool you use. Ask for another way to provide information if a form or document is inaccessible. Do not send sensitive files in an initial message.',
      ] },
    ],
  },
  {
    slug: 'security', title: 'Security & Reporting', summary: 'Protect your account and report a technical concern responsibly.',
    sections: [
      { id: 'account', title: 'Protect your account', bullets: [
        'Use a strong, unique password and do not send it to anyone, including support.',
          'Forgot password lets you request a reset link. Links expire after 30 minutes, can be used once, and end existing sessions when used. Never share a reset link.',
        'Sign out on shared devices. The Account page lets you change your password and sign out across devices.',
        'Use the secure site address provided by your organization and keep your browser current.',
      ] },
      { id: 'report', title: 'Reporting a concern', paragraphs: [
        'Use the Contact & Legal Information page to reach the team. Include the affected page, a description, the time and a safe way to reproduce the issue. Do not access additional records, disrupt the service or send private documents to demonstrate a problem.',
        'A report is not permission to test the service. Testing requires written authorization and an agreed scope. This portal does not publish a reward program or promise a payment for reports.',
      ] },
      { id: 'scope', title: 'About service protections', paragraphs: [
        'The application uses account access controls and session protections. Actual hosting protections and operational procedures depend on the deployment. Do not infer that this particular installation holds a certification from branding or a link to corporate information.',
      ] },
    ],
  },
  {
    slug: 'data-requests', title: 'Data Requests', summary: 'Ask about access, corrections, copies or removal of information.',
    sections: [
      { id: 'requests', title: 'What you can ask for', paragraphs: [
        'Depending on applicable law and your relationship with the responsible organization, you may ask to access or correct personal information, receive a copy, request deletion, restrict certain uses or object to processing. Where permission is the basis for a use, you may withdraw it.',
        'If information was submitted on behalf of a business, start with that business or its procurement contact. Zamp.ai’s corporate privacy policy explains the distinction between the company’s own account information and customer-provided information.',
      ] },
      { id: 'send', title: 'How to make a request', bullets: [
        'Provide your account email, the organization concerned and a brief description of your request.',
        'Include a submission reference if you have one; do not include a password, full account number or identity document in the initial message.',
        'The team may ask for proportionate information to confirm your identity and explain any applicable limits or required retention.',
      ] },
      { id: 'timing', title: 'Response and complaints', paragraphs: [
        'The responsible organization should respond within the periods that apply to your request under local law. This page does not promise an instant deletion or override a legal duty to retain records. You may contact the relevant data protection authority where applicable.',
      ] },
    ],
  },
  {
    slug: 'licenses', title: 'Third-party Notices', summary: 'Credits and license texts for key interface components.',
    sections: [
      { id: 'licenses', title: 'Interface software and font licenses', paragraphs: [
        'The components listed below keep their original licenses and copyright notices. These terms apply to the respective components and do not grant rights in Zamp.ai branding or in documents submitted to the portal.',
        'This list covers key interface components, not every dependency used by the server or hosting environment. Additional dependencies retain the license notices distributed with them.',
      ], licenses: true },
      { id: 'brand', title: 'Brand asset attribution', paragraphs: [
        'The displayed Zamp wordmark is sourced from Zamp.ai’s official website and is used here to identify this Zamp.ai project. The logo is not licensed by the software or font licenses listed above.',
      ] },
    ],
  },
  {
    slug: 'contact', title: 'Contact & Legal Information', summary: 'Who operates this workspace and how to reach the right team.',
    corporate: { label: 'Contact Zamp.ai', href: CORPORATE.contact },
    sections: [
      { id: 'operator', title: 'About this project', paragraphs: [
        'This vendor onboarding project is under Zamp.ai. Zamp.ai’s corporate privacy policy identifies Varni Labs. The published corporate privacy policy and terms are linked throughout this policy center.',
        'For your account, documents or application status, use the procurement contact in your onboarding invitation or signed-in portal. For company or privacy correspondence, use the contact details below or Zamp.ai’s corporate contact page.',
      ], operator: true },
      { id: 'updates', title: 'Updates and applicable agreements', paragraphs: [
        'These portal notices may be updated when functionality or handling practices change. The date shown is the latest update to these local notices, not the effective date of an external corporate policy. Separate signed agreements and mandatory local rights continue to apply.',
      ] },
    ],
  },
]

export const FOOTER_GROUPS = [
  { title: 'Legal', slugs: ['privacy', 'terms', 'cookies', 'trademarks'] },
  { title: 'Trust & access', slugs: ['acceptable-use', 'accessibility', 'security', 'data-requests'] },
  { title: 'Company', slugs: ['licenses', 'contact'] },
]

export const policyPath = (slug) => `/policies/${slug}`
