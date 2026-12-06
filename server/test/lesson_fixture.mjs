// Test-only lesson data: a tiny charter (NOT the real teaching rules) and two objectives, in the shape the Studio publishes.
const plan = (p) => [1, 2, 3].map((n) => ({ id: `${p}${n}`, title: `Step ${n}`, minutes: 5, purpose: `Purpose ${n}.` }));
const example = (subject) => ({ type: 'object', subject, items: [{ item_id: 'Q1', lo_code: '{{LO}}', question_text: '<exact question>', modelled_on: ['<key>'] }] });

export const charter = {
  template_version: 'prompt-templates/test',
  intro: 'TEST INTRO: you are the tutor.',
  order: ['rules', 'context', 'objective', 'prerequisites', 'evidence', 'plan', 'approach', 'scope', 'english', 'questions',
    'conventions', 'excerpts', 'reminder', 'report'],
  subject_names: { MATH: 'Mathematics', ENG: 'English', SCI: 'Science' },
  session_types: { tutoring: 'Tutoring - learn and practise', reassessment: 'Reassessment' },
  rules: { common: ['COMMON-RULE-ONE', 'COMMON-RULE-TWO'], MATH: ['MATH-RULE'], ENG: ['ENG-RULE'], SCI: ['SCI-RULE'],
    pictures: 'PICTURES-RULE', approach_change: 'CHANGE OF APPROACH: use simpler examples.' },
  teaching_methods: ['METHOD-A', 'METHOD-B'],
  bloom_ladder: ['LADDER-1'],
  methods_head: 'Teaching methods:',
  bloom_head: 'Adaptive Bloom ladder:',
  start_line: 'Starting rung: {start}.',
  rung_start: { novice: '1 remember', middle: '2 understand / 3 apply', strong: '3 apply' },
  conventions: ['M = method mark'],
  reminder: ['REMINDER-ONE'],
  plans: { MATH: { tutoring: plan('A'), practice: plan('P') }, ENG: { tutoring: plan('A') }, SCI: { tutoring: plan('A') },
    common: { reassessment: plan('R') } },
  plan_total: 'Planned total about {total} minutes.',
  stretch_line: 'STRETCH-LINE',
  scope_head: 'SCOPE-HEAD',
  scope_none: 'NO-SCOPE-YET',
  examples_note: 'EXAMPLES-FOR-YOU-ONLY',
  examples_none: 'NO-EXAMPLES-YET',
  english_spec_default: { text_type: 'article', length: '350 words' },
  char_limit: 30000,
  report: {
    workflow_id: 'claude-s9/1', activity_status: 'done|skipped',
    common: ['REPORT-WHEN-DONE'],
    purpose_guide: { tutoring: 'Label items practice or assessment.', reassessment: 'Label items assessment.' },
    after_common: ['REPORT-COPY-VERBATIM', 'Output format: the JSON report inside <session_report></session_report> tags.'],
    example: { MATH: example('MATH'), ENG: example('ENG'), SCI: example('SCI') },
  },
};

export const lesson = (code, over = {}) => ({
  lo_code: code, subject: 'MATH', lo_text: `Objective text for ${code}`, plain_language: 'In plain words', source_ref: 'Framework', source_page: '12',
  topic_name: 'Number', before: ['M1.0 Earlier thing'], after: ['M3.0 Later thing'],
  prerequisites: [{ lo_code: 'M0.1', lo_text: 'Add whole numbers' }],
  examples: [
    { item_key: 'EX-1', checked: true, source_title: 'Paper 1', edition: '2022', page_ref: '4', question_label: '3', subpart_label: 'a', max_marks: 2,
      bloom_level: 'apply', body_text: 'EXAMPLE-QUESTION-BODY-1', answer_text: '', mark_schemes: ['M1 for method', 'A1 for 12'],
      assets: [{ kind: 'diagram', page_ref: '4', description: 'A triangle', content: '' }] },
    { item_key: 'EX-2', checked: false, source_title: 'Paper 2', body_text: 'EXAMPLE-QUESTION-BODY-2', answer_text: 'Answer: 7', mark_schemes: [], assets: [] },
  ],
  scope: [{ item_key: 'SC-1', source_title: 'Textbook', source_type: 'textbook', page_ref: '88', body_text: 'SCOPE-TEXT-ONE' }],
  excerpts: [{ item_key: 'XE-1', source_key: 'SRC-9', source_title: 'Worksheet', page_ref: '2', checked: true, item_type: 'explanation', body_text: 'EXCERPT-TEXT' }],
  ...over,
});
