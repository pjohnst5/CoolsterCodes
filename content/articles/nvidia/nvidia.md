+++
title = "How I got a Job at Nvidia!!"
hook = "How I got a job at Nvidia, the software-engineering interview process in 2026, and everything in between."
image = "Nvidia2.png"
published_at = 2026-12-12T10:05:00-07:00
tags = ["Nvidia", "Career"]
youtube = ""
hidden = false
+++

## Microsoft's Voluntary Exit Offer
Microsoft was offering a voluntary exit offer with some stock and severance pay, and once that happened, I started looking for a new job. 

![](./MyVEOOffer.png)
*Microsoft's Voluntary Exit Offer*

Previously, I'd made a list of all the people I would contact in the case that I ever got laid off, so I just started going down the list. 

![](./list.png)
*The importance of networking! Always have a handy reference of who you can ask for help in a time of need.*

![](./my-job-search.png)
*My [job search](https://sankeymatic.com/build/?i=MIewtgDghgdglgUwM4AIoQgG0QExQFxBQG0BWABgF0VRMcBadLXAKFElkVSewT0JIAmAOzUASggBmCAE4y%2BLNiDqMMvPGSooJAKwQBjfApYTpcviQCMl8Qj2GFp2fI0AWagHU4%2BABY55AO4okjLgKBCh%2BshIJlLOFsSWgtQAkjBGMgBuiAHGaRnZCLlu1ADykmYx%2BbKFxSQAHLb2RjiKAFzs0PDIaGq4BEQAxABsrsKu9QBGLB3KDDz9g5KkAJwI5NNtTuZ4gwDMk%2DWCksMz1Vk5FoNTpPonM7oGLSiDUq7vrjNevv5FwaFgcKRaIvFauKAHeozcqVF6CQT6UikBAsJBwABeCBQQWG5HILBQKB8KFx%2BLAUBkAHM4DAUJgUEkCSgZAzBEz8AyoYTJihBPjJpSUPplCAWUsKhL2TJYEhoPJ0igAHIsGAgHBYoKMwnEihM2VQfQ0wXCUhMyai9Us%2DGE3wIMBYqBM4WYUUveruj1MkDQQ34ACeDJYkhdQX0AFcslB8BGseQAHSmwk0nyybwhMIgMP4NHq%2Bg0p0isUrYslr0%2B7wB%2BOuU2YKB%2BzMci2yNBZ8BRuD6Jk6MNIfBwST1mRwakwVDKwnd3v9v0IGA4MdM%2BSZWRIBCU6UQYnjtD4fAGnw04WQTAIIy9ogwBAU5D4Fi1yYITCoZ2uwZ49%2DWolwdVKpkHyk%2BNgAEcvGJpMpIIDpJIBpYkgMr0KuQ6SEy2CXvqhowIK8ZsoS8i1n2y5opiDKWJ%2B5KUvAA4Mnid5QA%2BmAwFA9q9BAV4yKgACaeoYlilinISuTDj4HKuDR96PpkUCYGGDoYGxnHgWGmCYBEBhwGikEoFxhIQCAaJ9pp9EgAETKCcBKCifi4kqXp3hwJpUCtlJw60p%2BSD6CmzGOYQ4FwOxHIPhB8hmvIUAANa6TSHKmpJ0lYkF5IcgA5AANHGSVMqpkhwAAHigSUZYSSBhhUuX5Rltr2iAFSrhyUAkmaKCfvoTVMngZKnvV9rpPZo6wGFCB%2BolHZaSh6l9mAkxSbAUScUAA) statistics broken down!*

## Job search and interviewing in 2026

Some of you might be wondering (as I was myself) what interviewing would be like in 2026 with the whole introduction of AI and whatnot. 

Surprisingly, a lot of the interview questions are still LeetCode! Let's go through some of them together. 

## Questions I got asked - Reversi

![](./Reversi.png)
*One example question I got asked at a company, implement the game "Reversi".*

You can look up the game yourself, but basically they gave me a grid system in Python with a laptop in person to implement the game within 1 hour.

It was pretty tricky. The best strategy, though, is to start from where you place the piece and move outward from there, rather than all the other places inward to that piece.

You'll understand more once you read the rules of the game. 

High-level steps on how to implement this:

1. Switch turns
2. Put new piece on board
3. Calculate capture
4. Capture pieces
5. End game

## Questions I got asked - Bishops on board

The gist of this problem is: given two coordinates on a chessboard, how many moves would it take to move a single bishop from the beginning position to the end position? 

Some caveats about this are that the chessboard is not an x-y coordinate plane. It's just a single array with 64 numbers in it, starting at 1

- [1,2,3,4,5, ... , 64]

So then, if you were given the numbers `7` and `64`, you'd need to try and move the bishop here

![](./Chess.png)

## System design - Bit.ly URL shortener

Basically, I got asked this question in an assistant design interview. This YouTube video covers it very well, though, so I would just watch the YouTube video if I were you. 

![](https://youtu.be/iUU4O1sWtJA)

![](./Bitly.png)
*Always follow this design framework: Requirements (functiona, non-functional), Entities, API, System, Deep-dives*

## System design - Pen testing

I sucked at this one, so I unfortunately do not have a good answer for you. The idea was that it used to take days, if not weeks, for this autonomous penetration testing to finish before a client got any of the vulnerabilities back. The question was: how do you design it so that they can get more real-time updates of their vulnerabilities as the system finds them? 

![](./PenTest.png)
*A very well-drafted, structured system design question from a great company*

## Offers!

### [Horizon3.ai](https://horizon3.ai)

- Autonomous penetration testing! 😱
- I feel so bad. Horizon3 was such a great company, and the recruiter was so nice to me. Just Cold reached out to me on LinkedIn, and that's how I got set up with them.
- He was super patient and very communicative, but I feel bad because it sounded like I was about to take their offer, but then NVIDIA came in with theirs, so I declined. But this is a great company
- Offer extended; declined offer 🥲 (Sorry Tanner!!!)
    - `$190k` base pay, `$12k` stock, SDE II though (I did terribly on system design)
    - Fully remote though!!! And a super cool product

### [Neighbor](https://neighbor.com)

- Neighbor was honestly pretty weird with me. They reached out on LinkedIn, and we had an intro call. I told the recruiter my comp expectations. He told me that would probably be possible.
- I went through all the interviews, which were actually super duper hard. They called me back saying they wanted to downlevel me and offer me a lot less than the target comp I was asking for. They said I could come in for two more interviews to try and get to the senior band, so I did. Even then, the comp was way less than the recruiter originally told me, so it just felt like a lot of back and forth and misleading information.
- Also, they seemed way too hyped up about their product and the confidence that it would be as big as Airbnb or Uber, and that they would all be millionaires 😂
- Offer extended; declined offer 😎 (too misleading and weird expectations of company)
    - `$150k` salary, _up to_ `$10k` bonus, `20,000` shares (worth a supposed `$14 million` dollars in `6` years! 😂😆 Maybe I'm wrong, but if so great Neighbor)
    - They then tried to up the ante, by saying "Would the next pay ring convince you? `$179k` total comp" but I still said no 😂
    - 4 days in office

### [Yendo](https://yendo.com)

- This one was sad.. the Product is offering people a security-backed credit card or something where they put their car up as collateral to then take out a credit card.
- That already happens today, which is sad, but this company makes it easier for people to do that.
- I did not really want to be part of that, but they were really nice people anyways, and they did offer me something. I just said no. 
- Offer extended
    - `$190k` salary, `15%` bonus each year, `21,000` shares (valued at roughly `$120k`)
    - Fully remote

### [Nvidia!!](https://nvidia.com)

- Nvidia sent me three more jobs to interview for, even while I was interviewing for the first one, which I got an offer from.
- I ended up having to tell them, "Hey, I got an offer. I'll have to cancel these next upcoming interviews," which was nice. They reached out to me for four different jobs total
- Got the offer on the first one! 🤩
- They had me fly out to their campus as well! So fun 🙂
- OFFER EXTENDED; SIGNED THAT SHIZZ BABY!!
    - `$195k` salary, `$124k` stocks!! Vested at `40%`, `30%`, `20%`, `10%`!

![](./Nvidia.jpg)
*Me on Nvidia's campus for the first time ever!!*

## Resources!

- [Hello Interview](https://www.youtube.com/@hello_interview) was key for systme design. I found it the most clear, straightforward way to study for system design interviews! (Even though I am still not that good at them haha)
- [Neetcode.io!](https://neetcode.io/practice/practice/neetcode150) This was key to get my leetcode back up to speed. It had been nearly 7 years since I last interviewed and I was definitely rusty
- [My resume!](./Coolster_Codes_resume.pdf) This was the exact resume I used to apply to all these jobs

![](./Neetcode.png)
*The Neetcode problems I practed from the [Neetcode 150®](https://neetcode.io/practice/practice/neetcode150)*

[![](./Topmate.png)](https://topmate.io/pauldoesitall)
*Possible mentoring, check me out at [topmate.io!](https://topmate.io/pauldoesitall)*
