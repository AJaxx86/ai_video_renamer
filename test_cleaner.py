import re

def clean_response(text):
    # Pattern to find potential filenames ending in .mkv
    # We look for the last occurrence of something that looks like a filename
    # It must end in .mkv, can contain alphanumeric, spaces, dashes, underscores, parens
    
    # Strategy: Find all candidates, return the last one (often the "final answer")
    # or the one that looks most like a standalone filename.
    
    # Updated pattern to include apostrophes and potentially other common filename chars
    pattern = r'(?P<filename>[\w\s\-\(\)\.\']+\.mkv)'
    
    candidates = re.findall(pattern, text)
    
    if candidates:
        # Return the last candidate as it's usually the summary
        return candidates[-1].strip()
    return None

test_cases = [
    ("Sure, here is the renamed file: Armageddon Director's Cut (1998).mkv", "Armageddon Director's Cut (1998).mkv"),
    ("Armageddon (1998).mkv", "Armageddon (1998).mkv"),
    ("I think the best name is:\n\nMy Movie (2020).mkv\n\nHope this helps!", "My Movie (2020).mkv"),
    ("The file should be named `Calculated - Risk.mkv`.", "Calculated - Risk.mkv"),
    ("Here is the output:  \n  Final Name (2022).mkv  ", "Final Name (2022).mkv"),
    ("Sorry I cannot help.", None),
]

print("Running Regex Tests...")
failed = False
for input_text, expected in test_cases:
    result = clean_response(input_text)
    if result != expected:
        print(f"❌ Failed: '{input_text}'\n   Expected: '{expected}'\n   Got: '{result}'")
        failed = True
    else:
        print(f"✅ Passed: '{result}'")

if not failed:
    print("\n🎉 All Tests Passed!")
