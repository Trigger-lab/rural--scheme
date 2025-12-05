import tkinter as tk
from tkinter import ttk, scrolledtext, simpledialog, messagebox
import serial
import threading
import sqlite3
import re
import time
import queue

# ---------------- Serial Setup ----------------
# Common Raspberry Pi USB ports for ESP32
POSSIBLE_PORTS = [
    '/dev/ttyUSB0',  # Most common for USB-Serial adapters
    '/dev/ttyACM0',  # Common for direct USB devices
    '/dev/ttyUSB1',
    '/dev/ttyACM1',
    'COM8'  # Fallback for Windows
]

BAUD_RATE = 115200

# Try to find an available serial port
SERIAL_PORT = None
for port in POSSIBLE_PORTS:
    try:
        s = serial.Serial(port, BAUD_RATE, timeout=1)
        s.close()
        SERIAL_PORT = port
        print(f"Found device on {port}")
        break
    except (serial.SerialException, OSError):
        continue

if SERIAL_PORT is None:
    print("Could not find any connected devices on common ports. Please check your connection.")
    print("Tried ports:", ", ".join(POSSIBLE_PORTS))

try:
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.1)
except Exception as e:
    print(f"Error opening serial port: {e}")
    ser = None

# ---------------- Database Setup ----------------
conn = sqlite3.connect("patients.db")
c = conn.cursor()
c.execute("""
CREATE TABLE IF NOT EXISTS patients (
    idx INTEGER PRIMARY KEY,
    patient_id TEXT,
    name TEXT,
    household TEXT
)
""")
conn.commit()

# ---------------- Thread-safe Queue ----------------
serial_queue = queue.Queue()

# ---------------- Command Functions ----------------
def send_command(cmd):
    if ser and ser.is_open:
        ser.write((cmd + "\n").encode())
        append_output(f">>> {cmd}")
    else:
        append_output("Serial not connected!")

def list_patients():
    send_command("LIST")

def request_comment():
    selected = patient_table.selection()
    if not selected:
        messagebox.showwarning("No Selection", "Please select a patient from the table first!")
        return
    patient_id = patient_table.item(selected[0], 'values')[1]
    append_output(f"Requested comment for patient {patient_id}")
    send_command(f"SELECT {patient_id}")
    send_command("COMMENT")

def show_status():
    send_command("STATUS")

def next_vitals():
    selected = patient_table.selection()
    if not selected:
        messagebox.showwarning("No Selection", "Please select a patient from the table first!")
        return
    values = patient_table.item(selected[0], 'values')
    patient_idx = values[0]
    patient_name = values[2]

    # Step 1: Send SELECT
    send_command(f"SELECT {patient_idx}")

    # Step 2: Send NEXT to prompt Arduino for vitals
    send_command("NEXT")

    # Step 3: Prompt user to enter vitals
    bp = simpledialog.askstring("Blood Pressure", f"Enter BP for {patient_name} (e.g., 120/80):")
    if bp is None: return
    hr = simpledialog.askstring("Heart Rate", f"Enter Heart Rate for {patient_name} (BPM):")
    if hr is None: return
    temp = simpledialog.askstring("Temperature", f"Enter Temperature for {patient_name} (°C):")
    if temp is None: return

    # Step 4: Send vitals line by line
    for line in [bp, hr, temp]:
        if ser and ser.is_open:
            ser.write((line + "\n").encode())
            time.sleep(0.1)
        append_output(f">>> Sent: {line}")

def add_patient_to_db(idx, patient_id, name, household):
    c.execute("INSERT OR REPLACE INTO patients (idx, patient_id, name, household) VALUES (?, ?, ?, ?)",
              (idx, patient_id, name, household))
    conn.commit()
    refresh_patient_table()

def refresh_patient_table():
    for row in patient_table.get_children():
        patient_table.delete(row)
    for row in c.execute("SELECT * FROM patients ORDER BY idx"):
        patient_table.insert("", tk.END, values=row)

# ---------------- GUI ----------------
root = tk.Tk()
root.title("Patient Monitoring System - ESP32 Field Unit")
root.geometry("1100x900")  # Increased height to accommodate larger comment area

# Configure style
style = ttk.Style()
style.theme_use('clam')

# Configure colors
bg_color = "#f8f9fa"
header_color = "#2c3e50"
button_color = "#3498db"
success_color = "#27ae60"
warning_color = "#e74c3c"
output_bg = "#2c3e50"
output_fg = "#ecf0f1"
comment_bg = "#fff9e6"

root.configure(bg=bg_color)

# Header (smaller)
header_frame = tk.Frame(root, bg=header_color, height=60)
header_frame.pack(fill='x')
header_frame.pack_propagate(False)

tk.Label(header_frame, text="🏥 Patient Monitoring System", font=('Arial', 20, 'bold'), 
         bg=header_color, fg='white').pack(pady=15)

# Main container - smaller height
main_container = tk.Frame(root, bg=bg_color)
main_container.pack(fill='both', expand=True, padx=15, pady=8)

# Left Panel - Controls (compact)
control_frame = tk.LabelFrame(main_container, text=" Commands ", 
                              font=('Arial', 10, 'bold'), bg=bg_color, padx=10, pady=8)
control_frame.grid(row=0, column=0, sticky='nsew', padx=(0, 8), pady=2)

tk.Label(control_frame, text="ESP32 Commands", font=('Arial', 9, 'bold'), 
         bg=bg_color).grid(row=0, column=0, columnspan=1, pady=(0, 8), sticky='w')

# Command buttons with icons - compact layout
commands = [
    ("📋 LIST", list_patients),
    ("❤️ NEXT", next_vitals),
    ("💬 COMMENT", request_comment)
]

def create_command_button(parent, text, command_func, row):
    btn = tk.Button(parent, text=text, command=command_func, font=('Arial', 9),
                   bg=button_color, fg='white', padx=12, pady=6,
                   relief='flat', cursor='hand2')
    btn.grid(row=row, column=0, pady=4, padx=2, sticky='ew')
    btn.bind("<Enter>", lambda e, b=btn: b.configure(bg='#2980b9'))
    btn.bind("<Leave>", lambda e, b=btn: b.configure(bg=button_color))
    return btn

for i, (text, func) in enumerate(commands):
    create_command_button(control_frame, text, func, i+1)

# Connection status (compact)
status_frame = tk.Frame(control_frame, bg=bg_color)
status_frame.grid(row=len(commands)+2, column=0, pady=(10, 0), sticky='ew')

status_text = "Connected" if ser and ser.is_open else "Disconnected"
tk.Label(status_frame, text=f"Status: {status_text}", font=('Arial', 8, 'bold'), 
         bg=bg_color, fg=success_color if ser and ser.is_open else warning_color).pack()

# Right Panel - Patient Table (compact)
right_frame = tk.Frame(main_container, bg=bg_color)
right_frame.grid(row=0, column=1, sticky='nsew', pady=2)

tk.Label(right_frame, text="📋 Patients", font=('Arial', 11, 'bold'), 
         bg=bg_color).pack(anchor='w', pady=(0, 5))

# Table container with border - smaller
table_container = tk.Frame(right_frame, bg='white', relief='solid', borderwidth=1)
table_container.pack(fill='both', expand=True)

# Create treeview with scrollbar - reduced height
columns = ("idx", "patient_id", "name", "household")
patient_table = ttk.Treeview(table_container, columns=columns, show="headings", 
                             height=8, selectmode='browse')  # Reduced from 14 to 8

# Configure columns - slightly narrower
column_widths = {"idx": 60, "patient_id": 120, "name": 160, "household": 120}
for col in columns:
    patient_table.heading(col, text=col.replace('_', ' ').title())
    patient_table.column(col, width=column_widths.get(col, 80), anchor='center' if col == 'idx' else 'w')

# Add scrollbar
scrollbar = ttk.Scrollbar(table_container, orient="vertical", command=patient_table.yview)
patient_table.configure(yscrollcommand=scrollbar.set)
scrollbar.pack(side='right', fill='y')
patient_table.pack(side='left', fill='both', expand=True)

# Configure grid weights for main container
main_container.columnconfigure(0, weight=0)  # Controls take minimal space
main_container.columnconfigure(1, weight=1)  # Table takes remaining space
main_container.rowconfigure(0, weight=0)     # Fixed height for top section

# Bottom Panel - Output (main focus on Doctor Comments)
output_frame = tk.Frame(root, bg=bg_color)
output_frame.pack(fill='both', expand=True, padx=15, pady=(5, 15))

# Serial Output (very small)
serial_output_frame = tk.LabelFrame(output_frame, text=" Serial Log ", 
                                   font=('Arial', 10, 'bold'), bg=bg_color, padx=8, pady=6)
serial_output_frame.pack(fill='both', expand=False, pady=(0, 8))

output_text = scrolledtext.ScrolledText(serial_output_frame, width=110, height=4,  # Reduced from 5 to 4
                                        state='disabled', bg=output_bg, fg=output_fg,
                                        font=('Consolas', 9), relief='flat')
output_text.pack(fill='both', expand=True)

# Doctor Comments (largest section - increased height)
comments_frame = tk.Frame(output_frame, bg=bg_color)
comments_frame.pack(fill='both', expand=True)

comments_label_frame = tk.LabelFrame(comments_frame, text=" 💬 DOCTOR COMMENTS - PATIENT NOTES ", 
                                     font=('Arial', 16, 'bold'), bg=bg_color, padx=15, pady=15)
comments_label_frame.pack(fill='both', expand=True)

comments_text = scrolledtext.ScrolledText(comments_label_frame, width=110, height=18,  # Increased from 12 to 18
                                          state='disabled', bg=comment_bg,
                                          font=('Arial', 12), relief='flat')  # Increased font size
comments_text.pack(fill='both', expand=True)

def append_output(msg):
    output_text.configure(state='normal')
    output_text.insert(tk.END, msg + "\n")
    output_text.see(tk.END)
    output_text.configure(state='disabled')

def append_comment(msg):
    comments_text.configure(state='normal')
    comments_text.insert(tk.END, msg + "\n")
    comments_text.see(tk.END)
    comments_text.configure(state='disabled')

# ---------------- Serial Read Thread ----------------
pat_regex = re.compile(r"PAT:(\d+)\|([^\|]+)\|([^\|]+)\|([^\n]+)")

def read_serial():
    buffer = ""
    collecting_comment = False
    while True:
        if ser and ser.in_waiting > 0:
            try:
                data = ser.read(ser.in_waiting or 1)
                if data:
                    buffer += data.decode(errors='ignore')
                    while '\n' in buffer:
                        line, buffer = buffer.split('\n', 1)
                        line = line.strip()
                        if not line:
                            continue

                        # Doctor comment detection
                        if "COMMENT:{" in line:
                            collecting_comment = True
                            comments_text.configure(state='normal')
                            comments_text.delete('1.0', tk.END)
                            append_comment("📝 DOCTOR COMMENTS RECEIVED:\n" + "="*60 + "\n")
                            json_start = line.find("COMMENT:{") + len("COMMENT:")
                            append_comment(f"[RX] {line[json_start:]}\n")
                        elif collecting_comment:
                            append_comment(f"[RX] {line}\n")
                            if line.strip().endswith("}") or "Packet Size" in line or "times" in line:
                                collecting_comment = False
                                append_comment("\n" + "="*60 + "\nEND OF DOCTOR COMMENTS\n")
                        else:
                            append_output(f"[RX] {line}")

                        # Parse PAT lines for DB
                        match = pat_regex.search(line)
                        if match:
                            idx, pid, name, hh = match.groups()
                            add_patient_to_db(int(idx), pid, name, hh)
            except Exception as e:
                append_output(f"[RX ERROR] {e}")
        time.sleep(0.01)

# ---------------- Start Serial Thread ----------------
thread = threading.Thread(target=read_serial, daemon=True)
thread.start()

# Populate table on startup
refresh_patient_table()

# Configure window resize
root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=0)
root.rowconfigure(1, weight=1)

root.mainloop()