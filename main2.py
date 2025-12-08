import tkinter as tk
from tkinter import ttk, scrolledtext, simpledialog, messagebox
import serial
import threading
import sqlite3
import re
import time
import queue

# ---------------- Serial Setup ----------------
SERIAL_PORT = "/dev/ttyUSB0"  # Change to your ESP32 port
BAUD_RATE = 115200

try:
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.1)
except Exception as e:
    print(f"Error opening serial port: {e}")
    ser = None

# ---------------- Thread-safe Queue ----------------
serial_queue = queue.Queue()

# ---------------- Global Variables ----------------
patient_table = None  # Will be initialized in GUI setup
output_text = None    # Will be initialized in GUI setup
comments_text = None  # Will be initialized in GUI setup
root = None           # Will be set later

# ---------------- Database Functions ----------------
def init_database():
    """Initialize database in the main thread"""
    conn = sqlite3.connect("patients.db", check_same_thread=False)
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
    return conn, c

# Initialize database in main thread
conn, c = init_database()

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
    if patient_table is None:
        messagebox.showerror("Error", "Patient table not initialized!")
        return
        
    selected = patient_table.selection()
    if not selected:
        messagebox.showwarning("No Selection", "Please select a patient from the table first!")
        return
    values = patient_table.item(selected[0], 'values')
    patient_idx = values[0]      # index column
    patient_name = values[2]
    patient_id = values[1]

    append_output(f"Requesting comment for {patient_name} ({patient_id})")

    # ESP32 expects SELECT <index> then COMMENT
    send_command(f"SELECT {patient_idx}")
    send_command("COMMENT")

# ---------------- Virtual Keyboard Dialog ----------------
def show_virtual_keyboard(title, prompt, allowed_chars=None, initial_text=""):
    """
    Opens a Toplevel window with a simple on-screen keyboard.
    Returns the entered string or None if cancelled.
    """
    if allowed_chars is not None:
        allowed_set = set(allowed_chars)
    else:
        allowed_set = None

    result = {"value": None}

    win = tk.Toplevel(root)
    win.title(title)
    win.configure(bg="#ecf0f1")
    win.transient(root)
    win.grab_set()  # modal

    # Center window roughly
    win.geometry("400x400+300+200")

    tk.Label(win, text=prompt, font=('Arial', 12, 'bold'),
             bg="#ecf0f1").pack(pady=(10, 5))

    entry_var = tk.StringVar(value=initial_text)
    entry = tk.Entry(win, textvariable=entry_var, font=('Consolas', 14),
                     justify='center')
    entry.pack(pady=(0, 10), padx=10, fill='x')
    entry.focus_set()

    # Keyboard frame
    kb_frame = tk.Frame(win, bg="#ecf0f1")
    kb_frame.pack(pady=5)

    # Layout: digits + slash + controls
    buttons = [
        ['7', '8', '9'],
        ['4', '5', '6'],
        ['1', '2', '3'],
        ['0', '/', '←'],
        ['Clear', 'OK', 'Cancel']
    ]

    def on_char(ch):
        text = entry_var.get()
        if allowed_set is not None and ch not in allowed_set:
            return
        entry_var.set(text + ch)

    def on_backspace():
        entry_var.set(entry_var.get()[:-1])

    def on_clear():
        entry_var.set("")

    def on_ok():
        result["value"] = entry_var.get().strip()
        win.destroy()

    def on_cancel():
        result["value"] = None
        win.destroy()

    for r, row in enumerate(buttons):
        for c_idx, label in enumerate(row):
            if label == '←':
                cmd = on_backspace
            elif label == 'Clear':
                cmd = on_clear
            elif label == 'OK':
                cmd = on_ok
            elif label == 'Cancel':
                cmd = on_cancel
            else:
                cmd = lambda ch=label: on_char(ch)

            btn = tk.Button(
                kb_frame, text=label, width=6, height=2,
                font=('Arial', 10, 'bold'),
                command=cmd, bg="#bdc3c7", relief='raised'
            )
            btn.grid(row=r, column=c_idx, padx=3, pady=3, sticky='nsew')

    # Allow pressing Enter / Esc
    win.bind("<Return>", lambda e: on_ok())
    win.bind("<Escape>", lambda e: on_cancel())

    win.wait_window()
    return result["value"]

def next_vitals():
    """
    Works with the ESP32 code:

    - ESP32 prints prompts:
        Enter Systolic BP:
        Enter Diastolic BP:
        Enter Heart Rate:
    - Temperature comes from DS18B20 on pin 4 (no temperature input needed)
    """
    if patient_table is None:
        messagebox.showerror("Error", "Patient table not initialized!")
        return
        
    selected = patient_table.selection()
    if not selected:
        messagebox.showwarning("No Selection", "Please select a patient from the table first!")
        return

    values = patient_table.item(selected[0], 'values')
    patient_idx = values[0]
    patient_name = values[2]

    # Step 1: SELECT index on ESP32
    send_command(f"SELECT {patient_idx}")

    # Step 2: Tell ESP32 to start vitals entry
    send_command("NEXT")

    # Step 3: Use virtual keyboard for BP + HR
    bp = show_virtual_keyboard(
        title="Blood Pressure",
        prompt=f"Enter BP for {patient_name} (e.g., 120/80):",
        allowed_chars="0123456789/"
    )
    if not bp:  # None or empty
        return

    hr = show_virtual_keyboard(
        title="Heart Rate",
        prompt=f"Enter Heart Rate for {patient_name} (BPM):",
        allowed_chars="0123456789"
    )
    if not hr:
        return

    # Split BP into systolic / diastolic
    try:
        systolic, diastolic = bp.split("/")
        systolic = systolic.strip()
        diastolic = diastolic.strip()
    except ValueError:
        messagebox.showerror("Format Error", "BP format must be like 120/80")
        return

    # Step 4: Send vitals line by line
    lines_to_send = [systolic, diastolic, hr]

    for line in lines_to_send:
        if ser and ser.is_open:
            ser.write((line + "\n").encode())
            time.sleep(0.15)
        append_output(f">>> Sent: {line}")

# ---------------- DB Helper Functions ----------------
def add_patient_to_db_thread_safe(idx, patient_id, name, household):
    """Thread-safe database operation"""
    try:
        conn_local = sqlite3.connect("patients.db", check_same_thread=False)
        c_local = conn_local.cursor()
        c_local.execute(
            "INSERT OR REPLACE INTO patients (idx, patient_id, name, household) VALUES (?, ?, ?, ?)",
            (idx, patient_id, name, household)
        )
        conn_local.commit()
        conn_local.close()
        # Schedule UI update in main thread
        if root is not None:
            root.after(0, refresh_patient_table_ui)
    except Exception as e:
        print(f"Database error: {e}")

def clear_patients_in_db():
    try:
        conn_local = sqlite3.connect("patients.db", check_same_thread=False)
        c_local = conn_local.cursor()
        c_local.execute("DELETE FROM patients")
        conn_local.commit()
        conn_local.close()
        if root is not None:
            root.after(0, refresh_patient_table_ui)
    except Exception as e:
        print(f"Database clear error: {e}")

def refresh_patient_table_ui():
    """Update the UI with current database data"""
    if patient_table is None:
        return
        
    for row in patient_table.get_children():
        patient_table.delete(row)
    
    try:
        conn_local = sqlite3.connect("patients.db", check_same_thread=False)
        c_local = conn_local.cursor()
        for row in c_local.execute("SELECT * FROM patients ORDER BY idx"):
            patient_table.insert("", tk.END, values=row)
        conn_local.close()
    except Exception as e:
        print(f"Error refreshing table: {e}")

# Wrapper
def refresh_patient_table():
    refresh_patient_table_ui()

# ---------------- GUI ----------------
root = tk.Tk()
root.title("Patient Monitoring System - ESP32 Field Unit")
root.geometry("1200x900")

# Configure style
style = ttk.Style()
style.theme_use('clam')

bg_color = "#f8f9fa"
header_color = "#2c3e50"
button_color = "#3498db"
success_color = "#27ae60"
warning_color = "#e74c3c"
output_bg = "#2c3e50"
output_fg = "#ecf0f1"
comment_bg = "#fff9e6"

root.configure(bg=bg_color)

# Header
header_frame = tk.Frame(root, bg=header_color, height=60)
header_frame.pack(fill='x')
header_frame.pack_propagate(False)

tk.Label(header_frame, text="🏥 Patient Monitoring System", font=('Arial', 20, 'bold'), 
         bg=header_color, fg='white').pack(pady=15)

# Main container
main_container = tk.Frame(root, bg=bg_color)
main_container.pack(fill='both', expand=True, padx=15, pady=8)

# Left Panel - Controls
control_frame = tk.LabelFrame(main_container, text=" Commands ", 
                              font=('Arial', 10, 'bold'), bg=bg_color, padx=10, pady=8)
control_frame.grid(row=0, column=0, sticky='nsew', padx=(0, 8), pady=2)

tk.Label(control_frame, text="ESP32 Commands", font=('Arial', 9, 'bold'), 
         bg=bg_color).grid(row=0, column=0, columnspan=1, pady=(0, 8), sticky='w')

commands = [
    ("📋 LIST", list_patients),
    ("❤ NEXT", next_vitals),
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

# Connection status
status_frame = tk.Frame(control_frame, bg=bg_color)
status_frame.grid(row=len(commands)+2, column=0, pady=(10, 0), sticky='ew')

status_text = "Connected" if ser and ser.is_open else "Disconnected"
tk.Label(status_frame, text=f"Status: {status_text}", font=('Arial', 8, 'bold'), 
         bg=bg_color, fg=success_color if ser and ser.is_open else warning_color).pack()

# Right Panel - Patient Table
right_frame = tk.Frame(main_container, bg=bg_color)
right_frame.grid(row=0, column=1, sticky='nsew', pady=2)

tk.Label(right_frame, text="📋 Patients", font=('Arial', 11, 'bold'), 
         bg=bg_color).pack(anchor='w', pady=(0, 5))

table_container = tk.Frame(right_frame, bg='white', relief='solid', borderwidth=1)
table_container.pack(fill='both', expand=True)

columns = ("idx", "patient_id", "name", "household")
patient_table = ttk.Treeview(table_container, columns=columns, show="headings", 
                             height=8, selectmode='browse')

column_widths = {"idx": 60, "patient_id": 120, "name": 160, "household": 120}
for col in columns:
    patient_table.heading(col, text=col.replace('_', ' ').title())
    patient_table.column(col, width=column_widths.get(col, 80),
                         anchor='center' if col == 'idx' else 'w')

scrollbar = ttk.Scrollbar(table_container, orient="vertical", command=patient_table.yview)
patient_table.configure(yscrollcommand=scrollbar.set)
scrollbar.pack(side='right', fill='y')
patient_table.pack(side='left', fill='both', expand=True)

main_container.columnconfigure(0, weight=0)
main_container.columnconfigure(1, weight=1)
main_container.rowconfigure(0, weight=0)

# Bottom Panel - Output
output_frame = tk.Frame(root, bg=bg_color)
output_frame.pack(fill='both', expand=True, padx=15, pady=(5, 15))

output_frame.columnconfigure(0, weight=1)
output_frame.columnconfigure(1, weight=1)
output_frame.rowconfigure(0, weight=1)

# Serial Log
serial_frame = tk.Frame(output_frame, bg=bg_color)
serial_frame.grid(row=0, column=0, sticky='nsew', padx=(0, 5))

serial_label_frame = tk.LabelFrame(serial_frame, text=" 📡 Serial Communication Log ", 
                                   font=('Arial', 12, 'bold'), bg=bg_color, padx=10, pady=10)
serial_label_frame.pack(fill='both', expand=True)

output_text = scrolledtext.ScrolledText(serial_label_frame, width=50, height=18,
                                        state='disabled', bg=output_bg, fg=output_fg,
                                        font=('Consolas', 9), relief='flat')
output_text.pack(fill='both', expand=True)

# Doctor Comments
comments_frame = tk.Frame(output_frame, bg=bg_color)
comments_frame.grid(row=0, column=1, sticky='nsew', padx=(5, 0))

comments_label_frame = tk.LabelFrame(comments_frame, text=" 💬 DOCTOR COMMENTS - PATIENT NOTES ", 
                                     font=('Arial', 12, 'bold'), bg=bg_color, padx=10, pady=10)
comments_label_frame.pack(fill='both', expand=True)

comments_text = scrolledtext.ScrolledText(comments_label_frame, width=50, height=18,
                                          state='disabled', bg=comment_bg,
                                          font=('Arial', 10), relief='flat')
comments_text.pack(fill='both', expand=True)

def append_output(msg):
    if output_text is None:
        return
    output_text.configure(state='normal')
    output_text.insert(tk.END, msg + "\n")
    output_text.see(tk.END)
    output_text.configure(state='disabled')

def append_comment(msg):
    if comments_text is None:
        return
    comments_text.configure(state='normal')
    comments_text.insert(tk.END, msg + "\n")
    comments_text.see(tk.END)
    comments_text.configure(state='disabled')

# ---------------- Serial Read Thread ----------------
# ESP32 prints patient lines like: "0 ➜ Tendai (P-EA6CA8B1)"
patient_line_regex = re.compile(r"^(\d+)\s+➜\s+(.+)\s+\((.+)\)$")

def read_serial():
    buffer = ""
    collecting_doctor_comment = False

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

                        # Detect start of patient list, clear DB
                        if "=== Patient List ===" in line:
                            append_output(line)
                            clear_patients_in_db()
                            continue

                        # Detect doctor comment block from ESP32
                        if line.startswith("=== Doctor Comment ==="):
                            collecting_doctor_comment = True
                            append_comment("\n" + "="*60)
                            append_comment("🩺 DOCTOR COMMENT RECEIVED")
                            append_comment("="*60)
                            continue

                        if collecting_doctor_comment:
                            append_comment(line)
                            # End after "At: ..." line
                            if line.startswith("At: "):
                                collecting_doctor_comment = False
                                append_comment("="*60 + "\n")
                            continue

                        # Normal serial log
                        append_output(f"[RX] {line}")

                        # Parse patient lines: "<idx> ➜ <name> (<patient_id>)"
                        m = patient_line_regex.match(line)
                        if m:
                            idx_str, name, pid = m.groups()
                            idx = int(idx_str)
                            household = "N/A"  # placeholder
                            add_patient_to_db_thread_safe(idx, pid, name, household)

            except Exception as e:
                append_output(f"[RX ERROR] {e}")
        time.sleep(0.01)

# ---------------- Start Serial Thread ----------------
thread = threading.Thread(target=read_serial, daemon=True)
thread.start()

def initialize_gui():
    refresh_patient_table()
    append_output("System initialized. Click '📋 LIST' to retrieve patients from ESP32.")
    append_output(f"Serial status: {status_text}")

root.after(100, initialize_gui)

root.columnconfigure(0, weight=1)
root.rowconfigure(0, weight=0)
root.rowconfigure(1, weight=1)

root.mainloop()