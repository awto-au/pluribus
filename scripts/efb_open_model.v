// Behavioural stand-in for the MachXO2 EFB (SPI slave + WISHBONE), SIMULATION ONLY.
//
// RECOVERED vs MODELLED
// - Recovered from the bitstream: fabric port list, config (parameters, efb_decode.py).
// - Modelled (MachXO2 EFB SPI registers, FPGA-TN-02163 (TN1246) s.9 Tables 9.1-9.11; not
//   checked against silicon or the encrypted vendor simulator):
//     * WISHBONE classic slave, ACK one cycle after STB&CYC.
//     * SPI registers 0x54..0x5D (CR0..CR2, BR, CSR, TXDR, SR, RXDR, IRQ, IRQEN).
//     * Hardened SPI slave front end (mode 0, MSB first), driven from the lifted
//       SPISCKI/SPIMOSII/SPISCSN ports (the pad BB cells of the lift).  Pad
//       enables: SCK/MOSI EN=1 (input), MISO EN=0 (lift convention BB.T=EN).
//     * 0x00..0x1F: bridged to the PLL0 port (FPGA-TN-02163 Table 4.1); the PLL model owns the registers.
//     * Any other address: plain byte store.
// - Not modelled: I2C, timer/counter, UFM, PLL1 (0x20..0x3F), interrupts.
// SPISR bits (TN1246 / FPGA-TN-02163 Table 9.8): TIP 7, TRDY 4, RRDY 3, ROE 1, MDF 0; 6,5,2 reserved=0.
`timescale 1ns/1ps

module EFB #(
    parameter EFB_I2C1 = "DISABLED",
    parameter EFB_I2C2 = "DISABLED",
    parameter EFB_SPI = "DISABLED",
    parameter EFB_TC = "DISABLED",
    parameter SPI_MODE = "SLAVE",
    parameter SPI_CLK_DIVIDER = "1",
    parameter SPI_WAKEUP = "DISABLED",
    parameter SPI_LSB_FIRST = "DISABLED",
    parameter SPI_PHASE_ADJ = "DISABLED",
    parameter SPI_CLK_INV = "DISABLED",
    parameter SPI_SLAVE_HANDSHAKE = "DISABLED",
    parameter SPI_INTR_RXOVR = "DISABLED",
    parameter SPI_INTR_TXOVR = "DISABLED",
    parameter SPI_INTR_RXRDY = "DISABLED",
    parameter SPI_INTR_TXRDY = "DISABLED"
) (
    input  wire WBCLKI,
    input  wire WBRSTI,
    input  wire WBCYCI,
    input  wire WBSTBI,
    input  wire WBWEI,
    input  wire WBADRI0, WBADRI1, WBADRI2, WBADRI3,
    input  wire WBADRI4, WBADRI5, WBADRI6, WBADRI7,
    input  wire WBDATI0, WBDATI1, WBDATI2, WBDATI3,
    input  wire WBDATI4, WBDATI5, WBDATI6, WBDATI7,
    output wire WBACKO,
    output wire WBDATO0, WBDATO1, WBDATO2, WBDATO3,
    output wire WBDATO4, WBDATO5, WBDATO6, WBDATO7,
    input  wire SPISCSN,
    input  wire SPISCKI, SPIMOSII, SPIMISOI,
    output wire SPIIRQO,
    output wire SPISCKO, SPISCKEN, SPIMISOO, SPIMISOEN, SPIMOSIO, SPIMOSIEN,
    output wire PLLCLKO, PLLRSTO, PLL0STBO, PLLWEO,
    output wire PLLADRO0, PLLADRO1, PLLADRO2, PLLADRO3, PLLADRO4,
    output wire PLLDATO0, PLLDATO1, PLLDATO2, PLLDATO3,
    output wire PLLDATO4, PLLDATO5, PLLDATO6, PLLDATO7,
    input  wire PLL0DATI0, PLL0DATI1, PLL0DATI2, PLL0DATI3,
    input  wire PLL0DATI4, PLL0DATI5, PLL0DATI6, PLL0DATI7,
    input  wire PLL0ACKI
);
    wire [7:0] adr  = {WBADRI7, WBADRI6, WBADRI5, WBADRI4,
                       WBADRI3, WBADRI2, WBADRI1, WBADRI0};
    wire [7:0] dati = {WBDATI7, WBDATI6, WBDATI5, WBDATI4,
                       WBDATI3, WBDATI2, WBDATI1, WBDATI0};
    wire pll_sel = (adr[7:5] == 3'b000);   // PLL0 dynamic access 0x00..0x1F
    wire [7:0] pll_dati = {PLL0DATI7, PLL0DATI6, PLL0DATI5, PLL0DATI4,
                           PLL0DATI3, PLL0DATI2, PLL0DATI1, PLL0DATI0};

    localparam A_IRQ = 8'h5C, A_IRQEN = 8'h5D;
    localparam A_CR1 = 8'h55, A_CSR = 8'h58, A_TXDR = 8'h59, A_SR = 8'h5A,
               A_RXDR = 8'h5B;

    reg [7:0] regs [0:255];
    reg [7:0] dato = 8'h00;
    reg       ack  = 1'b0;

    reg [7:0] txdr = 8'h00, rxdr = 8'h00;
    reg       trdy = 1'b1, rrdy = 1'b0, toe = 1'b0, roe = 1'b0, tip = 1'b0;

    reg trace;                                  // +efb_trace prints every WB cycle
    integer wb_reads = 0, wb_writes = 0, spi_bytes = 0;
    reg [255:0] adr_seen = 256'b0;              // addresses touched by the fabric

    integer i;
    initial begin
        trace = $test$plusargs("efb_trace");
        for (i = 0; i < 256; i = i + 1) regs[i] = 8'h00;
        regs[A_CR1] = 8'h80;                    // SPE, from the recovered config payload
        regs[A_CSR] = 8'hFF;
    end

    // SPIIRQ bits 4/3/1/0 = TRDY/RRDY/ROE/MDF, W1C; SPIIRQO = |(SPIIRQ & SPIIRQEN) (TN-02163 Tables 9.10-9.11).
    reg [7:0] irq = 8'h00;
    assign SPIIRQO = |(irq & regs[A_IRQEN]);
    wire [7:0] sr = {tip, 2'b00, trdy, rrdy, 1'b0, roe, 1'b0};

    function [7:0] rd(input [7:0] a);
        case (a)
            A_SR:    rd = sr;
            A_RXDR:  rd = rxdr;
            A_IRQ:   rd = irq;
            A_TXDR:  rd = txdr;
            default: rd = regs[a];
        endcase
    endfunction

    always @(posedge WBCLKI) begin
        if (WBRSTI === 1'b1) begin
            ack  <= 1'b0;
            dato <= 8'h00;
        end else if ((WBSTBI === 1'b1) && (WBCYCI === 1'b1) && !ack && !pll_sel) begin
            adr_seen[adr] = 1'b1;
            if (WBWEI === 1'b1) begin
                wb_writes = wb_writes + 1;
                case (adr)
                    A_TXDR:       begin txdr <= dati; trdy <= 1'b0; end
                    A_SR, A_RXDR: ;
                    A_IRQ:        irq <= irq & ~dati;
                    default:      regs[adr] <= dati;
                endcase
                if (trace) $display("WB t=%0t WR a=%h d=%h", $time, adr, dati);
            end else begin
                wb_reads = wb_reads + 1;
                dato <= rd(adr);
                if (adr == A_RXDR) rrdy <= 1'b0;
                if (adr == A_SR)   begin toe <= 1'b0; roe <= 1'b0; end
                if (trace) $display("WB t=%0t RD a=%h d=%h", $time, adr, rd(adr));
            end
            ack <= 1'b1;
        end else begin
            ack <= 1'b0;
        end
    end

    assign {WBDATO7, WBDATO6, WBDATO5, WBDATO4,
            WBDATO3, WBDATO2, WBDATO1, WBDATO0} = pll_sel ? pll_dati : dato;
    assign WBACKO = pll_sel ? PLL0ACKI : ack;
    always @(posedge WBCLKI) if (PLL0STBO && PLL0ACKI) begin
        adr_seen[adr] = 1'b1;
        if (PLLWEO) wb_writes = wb_writes + 1; else wb_reads = wb_reads + 1;
        if (trace) $display("WB t=%0t PLL %s a=%h d=%h", $time, PLLWEO ? "WR" : "RD", adr, PLLWEO ? dati : pll_dati);
    end

    // SPI slave, mode 0, MSB first.  TX byte = TXDR if loaded (TRDY=0) else 0x00 (+TOE);
    // RX: RXDR <= byte, RRDY=1 (+ROE if the previous byte was never read).
    reg [7:0] rx_sh = 8'h00, txb = 8'h00;
    reg [2:0] bitcnt = 3'd0;
    assign SPISCKO = 1'b0, SPISCKEN = 1'b1, SPIMOSIO = 1'b0, SPIMOSIEN = 1'b1;
    assign SPIMISOO = SPISCSN ? 1'b0 : txb[7 - bitcnt], SPIMISOEN = 1'b0;
    // PLL0 bridge: WB cycle passes through; ACK and read data come back from the PLL (#246)
    assign PLLCLKO = WBCLKI, PLLRSTO = (WBRSTI === 1'b1);
    assign PLL0STBO = pll_sel & (WBSTBI === 1'b1) & (WBCYCI === 1'b1), PLLWEO = (WBWEI === 1'b1);
    assign {PLLADRO4, PLLADRO3, PLLADRO2, PLLADRO1, PLLADRO0} = adr[4:0];
    assign {PLLDATO7, PLLDATO6, PLLDATO5, PLLDATO4,
            PLLDATO3, PLLDATO2, PLLDATO1, PLLDATO0} = dati;

    always @(negedge SPISCSN) begin
        bitcnt = 3'd0;
        txb = trdy ? 8'h00 : txdr;
        tip = 1'b1;
    end
    always @(posedge SPISCSN) begin tip = 1'b0; bitcnt = 3'd0; end
    always @(posedge SPISCKI) if (SPISCSN === 1'b0) begin
        rx_sh = {rx_sh[6:0], SPIMOSII};
        if (bitcnt == 3'd7) begin
            if (rrdy) begin roe = 1'b1; irq[1] = 1'b1; end
            rxdr = rx_sh;
            rrdy = 1'b1; irq[3] = 1'b1;
            txb = trdy ? 8'h00 : txdr;   // next byte's TX data: TXDR if the fabric loaded it during this byte
            if (trdy) toe = 1'b1; else begin trdy = 1'b1; irq[4] = 1'b1; end
            spi_bytes = spi_bytes + 1;
        end
        bitcnt = bitcnt + 3'd1;
    end

    task wb_poke(input [7:0] a, input [7:0] d);
        begin regs[a] = d; end
    endtask
    function [7:0] wb_peek(input [7:0] a);
        begin wb_peek = rd(a); end
    endfunction
endmodule
