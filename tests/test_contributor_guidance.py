"""Check the repository instructions without needing an agent or network."""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
AGENTS = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
COPILOT = (ROOT / '.github/copilot-instructions.md').read_text(encoding='utf-8')
TEMPLATE = ROOT / '.github/pull_request_template.md'


class ContributorGuidanceTests(unittest.TestCase):
    def test_agent_entry_points(self):
        self.assertIn('@AGENTS.md', (ROOT / 'CLAUDE.md').read_text().splitlines())
        heading = '## Code review rules\n'
        self.assertEqual(AGENTS.count(heading), 1)
        excerpt = AGENTS.split(heading)[1].split('\n## ', 1)[0].strip()
        self.assertTrue(excerpt)
        self.assertEqual(COPILOT.count(heading), 1)
        self.assertEqual(COPILOT.split(heading)[1].strip(), excerpt,
                         'Sync the review excerpt from AGENTS.md into the Copilot instructions')

    def test_rule_references_are_defined_and_unique(self):
        definitions = re.findall(r'^- \*\*([A-Z]+-\d+)\*\* ', AGENTS, re.MULTILINE)
        self.assertTrue(definitions)
        self.assertEqual(len(definitions), len(set(definitions)))
        for name in ('AGENTS.md', 'CONTRIBUTING.md', 'docs/design-principles.md'):
            with self.subTest(name=name):
                references = set(re.findall(r'\b(?:UX|ARCH|SEC|TEST)-\d+\b', (ROOT / name).read_text()))
                self.assertFalse(references.difference(definitions), references.difference(definitions))

    def test_contributor_paths(self):
        self.assertIn('](CONTRIBUTING.md)', (ROOT / 'README.md').read_text())
        template = TEMPLATE.read_text()
        self.assertIn('- [ ]', template)
        for name in ('AGENTS.md', 'CONTRIBUTING.md'):
            self.assertIn(name, template)
        for name in ('AGENTS.md', 'CONTRIBUTING.md', '.github/copilot-instructions.md',
                     'docs/design-principles.md'):
            doc = ROOT / name
            for link in re.findall(r'\]\(([^)]+)\)', doc.read_text()):
                if '://' in link:
                    continue
                with self.subTest(source=name, link=link):
                    filename, _, anchor = link.partition('#')
                    target = (doc.parent / filename).resolve() if filename else doc
                    self.assertTrue(target.is_relative_to(ROOT) and target.is_file())
                    if anchor:
                        headings = re.findall(r'^#+ (.+)$', target.read_text(), re.MULTILINE)
                        slugs = [re.sub(r'[^\w -]', '', h.lower()).replace(' ', '-') for h in headings]
                        self.assertIn(anchor, slugs)
