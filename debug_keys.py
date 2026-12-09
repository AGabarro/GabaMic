"""Run this script to see exactly what pynput receives when you press keys.
Press Alt+S a few times, then Ctrl+C to quit.
"""
from pynput.keyboard import Key, Listener

def on_press(key):
    char = getattr(key, 'char', None)
    vk   = getattr(key, 'vk', None)
    print(f"PRESS   key={key!r:30}  char={char!r:10}  vk={vk}")

def on_release(key):
    char = getattr(key, 'char', None)
    vk   = getattr(key, 'vk', None)
    print(f"release key={key!r:30}  char={char!r:10}  vk={vk}")

print("Listening — press Alt+S a few times, then Ctrl+C to quit")
with Listener(on_press=on_press, on_release=on_release) as l:
    l.join()
