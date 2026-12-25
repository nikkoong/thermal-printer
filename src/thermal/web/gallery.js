// Ready-made prints. Each item either fills in the note or draws a picture for it.
// `fields` asks for details first; `make` returns what to put on the page.

const PICTURE_WIDTH = 348; // The printable width inside the margins, so nothing is rescaled.

function shuffled(items) {
  const result = [...items];
  for (let i = result.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

function picture(height, draw) {
  const canvas = document.createElement("canvas");
  canvas.width = PICTURE_WIDTH;
  canvas.height = height;
  const context = canvas.getContext("2d");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = context.strokeStyle = "#000";
  draw(context);
  // Solid black and white, so the printer does not dot the soft edges of text.
  const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
  for (let i = 0; i < pixels.data.length; i += 4) {
    pixels.data.fill(pixels.data[i] < 140 ? 0 : 255, i, i + 3);
  }
  context.putImageData(pixels, 0, 0);
  return canvas.toDataURL("image/png");
}

function longDate() {
  return new Date().toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
}

/** Digits that may go in a cell without breaking the rules. */
function sudokuOptions(grid, cell) {
  const row = Math.floor(cell / 9);
  const column = cell % 9;
  const used = new Set();
  for (let i = 0; i < 9; i += 1) {
    used.add(grid[row * 9 + i]);
    used.add(grid[i * 9 + column]);
    used.add(grid[(row - (row % 3) + Math.floor(i / 3)) * 9 + column - (column % 3) + (i % 3)]);
  }
  return [1, 2, 3, 4, 5, 6, 7, 8, 9].filter((digit) => !used.has(digit));
}

/** Count solutions up to `limit`, leaving the last one found in `grid` when limit is 1. */
function solveSudoku(grid, limit) {
  let best = -1;
  let bestOptions = null;
  for (let cell = 0; cell < 81; cell += 1) {
    if (grid[cell]) continue;
    const options = sudokuOptions(grid, cell);
    if (!bestOptions || options.length < bestOptions.length) {
      best = cell;
      bestOptions = options;
    }
  }
  if (best < 0) return 1;
  let found = 0;
  for (const digit of shuffled(bestOptions)) {
    grid[best] = digit;
    found += solveSudoku(grid, limit - found);
    if (found >= limit) {
      if (limit > 1) grid[best] = 0;
      return found;
    }
  }
  grid[best] = 0;
  return found;
}

/** A puzzle with exactly one solution. */
function makeSudoku() {
  const grid = Array(81).fill(0);
  solveSudoku(grid, 1);
  let clues = 81;
  for (const cell of shuffled(grid.keys())) {
    if (clues <= 32) break;
    const digit = grid[cell];
    grid[cell] = 0;
    if (solveSudoku([...grid], 2) === 1) clues -= 1;
    else grid[cell] = digit;
  }
  return grid;
}

function sudokuPicture() {
  const grid = makeSudoku();
  const size = 38;
  const left = (PICTURE_WIDTH - size * 9) / 2;
  return picture(size * 9 + 6, (context) => {
    context.font = "600 25px -apple-system, system-ui, sans-serif";
    context.textAlign = "center";
    context.textBaseline = "middle";
    grid.forEach((digit, cell) => {
      if (!digit) return;
      context.fillText(digit, left + ((cell % 9) + 0.5) * size, 4.5 + (Math.floor(cell / 9) + 0.5) * size);
    });
    for (let i = 0; i <= 9; i += 1) {
      const thick = i % 3 ? 1 : 4;
      const at = i * size - Math.floor(thick / 2);
      context.fillRect(left + at, 1, thick, size * 9 + 4);
      context.fillRect(left - 2, 3 + at, size * 9 + 4, thick);
    }
  });
}

/** Carve a maze with one path between any two cells. */
function makeMaze(columns, rows) {
  const open = new Set(); // "a-b" for each removed wall, lower cell first
  const visited = new Set([0]);
  const stack = [0];
  while (stack.length) {
    const cell = stack[stack.length - 1];
    const x = cell % columns;
    const y = Math.floor(cell / columns);
    const next = shuffled([
      x > 0 && cell - 1,
      x < columns - 1 && cell + 1,
      y > 0 && cell - columns,
      y < rows - 1 && cell + columns,
    ]).find((other) => other !== false && !visited.has(other));
    if (next === undefined) {
      stack.pop();
      continue;
    }
    open.add(`${Math.min(cell, next)}-${Math.max(cell, next)}`);
    visited.add(next);
    stack.push(next);
  }
  return open;
}

function mazePicture() {
  const columns = 17;
  const rows = 22;
  const size = 20;
  const open = makeMaze(columns, rows);
  return picture(rows * size + 3, (context) => {
    for (let y = 0; y < rows; y += 1) {
      for (let x = 0; x < columns; x += 1) {
        const cell = y * columns + x;
        if (x < columns - 1 && !open.has(`${cell}-${cell + 1}`)) context.fillRect((x + 1) * size, y * size, 3, size + 3);
        if (y < rows - 1 && !open.has(`${cell}-${cell + columns}`)) context.fillRect(x * size, (y + 1) * size, size + 3, 3);
      }
    }
    // Outer walls, open at the top left and bottom right.
    context.fillRect(0, 0, 3, rows * size + 3);
    context.fillRect(columns * size, 0, 3, rows * size + 3);
    context.fillRect(size, 0, (columns - 1) * size + 3, 3);
    context.fillRect(0, rows * size, (columns - 1) * size + 3, 3);
  });
}

function habitPicture(names) {
  const top = 34;
  const rowHeight = 42;
  const box = 24;
  const first = 138;
  const step = 30;
  return picture(top + rowHeight * names.length, (context) => {
    context.font = "600 17px -apple-system, system-ui, sans-serif";
    context.textBaseline = "middle";
    context.lineWidth = 2;
    context.textAlign = "center";
    [..."MTWTFSS"].forEach((day, i) => context.fillText(day, first + i * step + box / 2, 16));
    context.textAlign = "left";
    names.forEach((name, row) => {
      const y = top + row * rowHeight;
      context.fillText(name, 0, y + box / 2, first - 12);
      for (let i = 0; i < 7; i += 1) context.strokeRect(first + i * step + 1, y + 1, box - 2, box - 2);
    });
  });
}

function wifiCode({ network, password }) {
  const escape = (text) => text.replace(/([\\;,:"])/g, "\\$1");
  return password
    ? `WIFI:T:WPA;S:${escape(network)};P:${escape(password)};;`
    : `WIFI:T:nopass;S:${escape(network)};;`;
}

const GALLERY = [
  {
    icon: "🛒", name: "Shopping List",
    make: () => ({ style: "task", title: "Shopping", message: "Milk\nEggs\nBread\nFruit\nCoffee" }),
  },
  {
    icon: "☀️", name: "Day Plan",
    make: () => ({
      style: "note", title: "Today",
      message: `${longDate()}\n\n## Must do\n[ ] \n[ ] \n[ ] \n\n## Nice to do\n[ ] \n[ ] \n\n## Notes\n\n\n`,
    }),
  },
  {
    icon: "📶", name: "Wi-Fi Card",
    fields: [
      { id: "network", label: "Network", required: true },
      { id: "password", label: "Password" },
    ],
    make: (values) => ({
      style: "note", title: "Guest Wi-Fi", qr: wifiCode(values), private: true,
      message: `**${values.network}**${values.password ? `\n\nPassword: ${values.password}` : ""}\n\nPoint your camera at the code to join.`,
    }),
  },
  {
    icon: "🔢", name: "Sudoku",
    make: () => ({ style: "note", title: "Sudoku", image: sudokuPicture() }),
  },
  {
    icon: "🌀", name: "Maze",
    make: () => ({ style: "note", title: "Maze", image: mazePicture() }),
  },
  {
    icon: "✅", name: "Habit Tracker",
    fields: [{ id: "habits", label: "Habits", value: "Water, Exercise, Read, Sleep 8h", required: true }],
    make: ({ habits }) => ({
      style: "note", title: "This Week",
      image: habitPicture(habits.split(",").map((name) => name.trim()).filter(Boolean).slice(0, 12)),
    }),
  },
  {
    icon: "🧳", name: "Packing List",
    make: () => ({ style: "task", title: "Packing", message: "Passport\nCharger\nToothbrush\nMedicine\nHeadphones\nUnderwear\nSocks\nJacket" }),
  },
  {
    icon: "📝", name: "Meeting Notes",
    make: () => ({ style: "note", title: "Meeting", message: `${longDate()}\n\n## Decisions\n- \n- \n\n## Next steps\n[ ] \n[ ] \n[ ] ` }),
  },
  {
    icon: "🏷️", name: "Label",
    fields: [{ id: "text", label: "Label", value: "FRAGILE", required: true }],
    make: ({ text }) => ({ style: "sticker", message: text }),
  },
  {
    icon: "💌", name: "Thank-You",
    fields: [{ id: "name", label: "To", required: true }],
    make: ({ name }) => ({ style: "quote", title: `For ${name}`, message: "Thank you. It meant a lot.", footer: "with love" }),
  },
];
