"""Small deterministic semantic boundary fixtures shared by runner and tests."""
def edge_fixtures():
    return {'empty':b'', 'eof':b'one paragraph without final newline',
            'blank_records':b'alpha beta gamma\n\nsecond paragraph\n\nthird paragraph\n',
            'indent':b'        first paragraph\n\t\tnext paragraph\n',
            'tab_history':b'a\tb\n\n        next paragraph\n',
            'mixed_tabs':b'        first paragraph\n\nword\tone two\n\n        last paragraph\n',
            'spaces':b'  first paragraph\n\n    second paragraph\n',
            'long_record':b'word '*20000+b'\n',
            'ordinary':b'alpha beta gamma delta\n\nsecond paragraph words\n'}
