"""Launch the local Sheep Segmentation desktop application."""
import tkinter as tk

from interface import Application


def main():
    root = tk.Tk()
    Application(root)
    root.mainloop()


if __name__ == '__main__':
    main()
