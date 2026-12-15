module top (
    input wire clk,
    input wire clk1,
    input wire clk2,
    input wire clk3,
    input wire clk4,
    input wire clk5,
    input wire clk6,
    input wire clk7,
    input wire rst,
    input wire ce,
    input wire d,
    output wire q
);
reg [99:0] r0;
always @(posedge clk) if (rst) r0 <= 0; else if (ce) r0 <= {r0[98:0], d};
reg [99:0] r1;
always @(posedge clk1) if (rst) r1 <= 0; else if (ce) r1 <= {r1[98:0], d};
reg [99:0] r2;
always @(posedge clk2) if (rst) r2 <= 0; else if (ce) r2 <= {r2[98:0], d};
reg [99:0] r3;
always @(posedge clk3) if (rst) r3 <= 0; else if (ce) r3 <= {r3[98:0], d};
reg [99:0] r4;
always @(posedge clk4) if (rst) r4 <= 0; else if (ce) r4 <= {r4[98:0], d};
reg [99:0] r5;
always @(posedge clk5) if (rst) r5 <= 0; else if (ce) r5 <= {r5[98:0], d};
reg [99:0] r6;
always @(posedge clk6) if (rst) r6 <= 0; else if (ce) r6 <= {r6[98:0], d};
reg [99:0] r7;
always @(posedge clk7) if (rst) r7 <= 0; else if (ce) r7 <= {r7[98:0], d};
reg qr; always @(posedge clk) qr <= ^{r0[99], r1[99], r2[99], r3[99], r4[99], r5[99], r6[99], r7[99]};
assign q = qr;
endmodule
